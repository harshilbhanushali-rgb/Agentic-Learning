"""Hide client names in everything the Brain MCP hands out.

Course material leaves Joveo: Claude writes it into Honen, an outside company's product, and
learners may be anyone. The Brain's text names clients in four ways, and all four are hidden
by default (decided 2026-12-04):

  * email addresses                      -> [email]
  * client email domains (`acmeco.com`)  -> [client]   (playbook evidence carries these)
  * client company names                 -> [client]   (from those domains, and from the
                                                        `<account>_joveo_<subject>` filenames)
  * client people's names                -> [name]     (from each call's speakers.json)

WHERE THE NAMES COME FROM. Every transcript has a `<stem>.speakers.json` from Avoma listing
the attendees with their emails and an `is_rep` flag. Anyone not on a Joveo address and not
a rep is a client. Their domains give the company (the same rule as
ask_naren.citations.account_from_domain) and their names give the people.

IT IS BEST EFFORT, and the server's instructions say so. A client mentioned only in speech,
never on an attendee list or a filename, is not known here and stays visible. So does a
misspelt transcription of a known name. Over-hiding is preferred to leaking, with one
exception for readability: a PERSON's name that is also an everyday English word (Will, Mark,
Grant) is left alone, because hiding every "will" would wreck the text. Company names are
hidden even then, in their capitalised form only ("Summit", not "summit").
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

# Mail providers, not employers: an attendee on gmail names no company.
_FREE_MAIL = {"gmail", "googlemail", "yahoo", "outlook", "hotmail", "icloud", "aol", "live",
              "msn", "protonmail", "proton", "me", "mail", "ymail", "gmx", "zoho", "rediffmail"}
_PUBLIC_SUFFIX_HEADS = {"co", "com", "net", "org", "ac", "gov", "edu"}
_JOVEO = ("joveo.com",)
# Never hidden, whatever an attendee list says: the company and how transcripts misspell it.
_ALWAYS_KEEP = {"joveo", "jovio", "jovia", "naren"}
# The INDUSTRY a course has to be able to name: job boards and publishers, ATS and CRM
# vendors, and the platforms they run on. Their people attend some calls (publisher and
# partner calls), so their domains look exactly like a client's -- measured 2026-12-04:
# Indeed, ZipRecruiter, LinkedIn, Workday, iCIMS, Bullhorn, SAP and Google were all being
# hidden, which turns "Jovio_indeed, Jovio_ziprecruiter" into nonsense. They are the subject
# matter, not the customer being protected. Clients stay hidden.
INDUSTRY_NAMES = {
    # job boards, publishers, programmatic
    "indeed", "ziprecruiter", "linkedin", "glassdoor", "monster", "careerbuilder", "craigslist",
    "snagajob", "jooble", "adzuna", "talent", "appcast", "pandologic", "recruitics", "dice",
    "handshake", "simplyhired", "jobcase", "neuvoo", "stepstone", "reed", "totaljobs", "seek",
    "naukri", "xing", "jobget", "upward", "wayup", "builtin", "hireology", "joblift", "jobrapido",
    "facebook", "instagram", "meta", "google", "youtube", "tiktok", "reddit", "twitter", "bing",
    "microsoft", "snapchat", "spotify", "pandora", "nextdoor", "whatsapp", "telegram", "twilio",
    # ATS, CRM, HR tech
    "workday", "greenhouse", "lever", "icims", "taleo", "oracle", "successfactors", "sap",
    "bullhorn", "jobvite", "smartrecruiters", "avature", "phenom", "paradox", "eightfold",
    "beamery", "workable", "ukg", "kronos", "adp", "ceridian", "dayforce", "cornerstone",
    "jazzhr", "breezy", "teamtailor", "recruitee", "pinpoint", "fountain", "hirevue", "sense",
    "radancy", "talentegy", "clinch", "yello", "gem", "salesforce", "hubspot", "dynamics",
    "servicenow", "persona", "calendly", "zoom", "slack", "teams", "outlook", "gmail", "avoma",
    "gong", "tableau", "looker", "snowflake", "bigquery", "segment", "hotjar", "amazon", "aws",
}
# Two-letter tokens and very short ones match too much ordinary text to be safe to hide.
_MIN_LEN = 3
# Not names, though they show up in Avoma's name fields.
_NOT_NAMES = {"the", "and", "team", "admin", "info", "hr", "recruiting", "talent", "careers",
              "jobs", "hiring", "notetaker", "assistant", "meeting", "room", "phone", "guest"}

_EMAIL = re.compile(r"[\w.%+-]+@[\w.-]+\.[A-Za-z]{2,}")
# Splits names into words, keeping accented letters ("Müller" stays one word).
_SPLIT = re.compile(r"[\W\d_]+")
# Word edges that also treat `_` and `.` as edges, so "20240808_joveo_for_acme_onboarding"
# and "acme.com" hide a known "acme" too -- `\b` would not, `_` being a word character to it.
# Letters and digits in any script are inside a word.
_L, _R = r"(?<![^\W_])", r"(?![^\W_])"
_DATED_ACCOUNT = re.compile(r"^\d{8}_(?P<slug>.+?)_joveo_")
_JOVEO_FOR = re.compile(r"^\d{8}_joveo_for_(?P<slug>[a-z0-9]+)_", re.I)
_DATED_FILENAME = re.compile(r"(?<![^\W_])\d{8}_\w+")
# Any web domain at all, as a last net for client domains no attendee list or playbook named.
_ANY_DOMAIN = re.compile(
    r"(?<![\w@.-])(?:[a-z0-9-]+\.)+(?:com|io|ai|net|org|co|us|uk|in|de|fr|au|ca|nl|jp|sg)"
    r"(?:\.[a-z]{2})?(?![\w-])", re.I)


def _registrable_index(labels: list[str]) -> int | None:
    if len(labels) < 2:
        return None
    i = len(labels) - 2
    if labels[i] in _PUBLIC_SUFFIX_HEADS and len(labels) >= 3:
        i -= 1
    return i if re.fullmatch(r"[a-z0-9-]+", labels[i] or "") else None


def registrable_label(domain: str) -> str | None:
    """`talent.acmeco.com` -> `acmeco`, `example.co.uk` -> `example`."""
    labels = [p for p in domain.lower().strip(".").split(".") if p]
    i = _registrable_index(labels)
    return labels[i] if i is not None else None


def registrable_domain(domain: str) -> str | None:
    """`talent.acmeco.com` -> `acmeco.com`: what playbook evidence records as `account`."""
    labels = [p for p in domain.lower().strip(".").split(".") if p]
    i = _registrable_index(labels)
    return ".".join(labels[i:]) if i is not None else None


def _tokens(text: str) -> list[str]:
    return [t.lower() for t in _SPLIT.split(text or "") if t]


def load_dictionary(path: Path = Path("/usr/share/dict/words")) -> frozenset[str]:
    """Everyday words: the ALL-LOWERCASE entries of the system word list. Its capitalised
    entries are proper nouns (names, brands), which is exactly what must NOT count as an
    everyday word. Empty when the file is missing, which only means more gets hidden."""
    try:
        return frozenset(w.strip() for w in path.read_text(errors="ignore").splitlines()
                         if w.strip().islower())
    except OSError:
        return frozenset()


@dataclass
class NameLists:
    companies: set[str] = field(default_factory=set)   # lowercase labels: "acmeco"
    domains: set[str] = field(default_factory=set)     # "acmeco.com"
    people: set[str] = field(default_factory=set)      # lowercase tokens: "jane", "roe"
    # Joveo staff tokens, the industry's names, and the Brain's own vocabulary.
    keep: set[str] = field(default_factory=lambda: set(_ALWAYS_KEEP | INDUSTRY_NAMES))

    def add_speaker(self, name: str, email: str, is_rep: bool) -> None:
        email = (email or "").strip().lower()
        domain = email.split("@", 1)[1] if "@" in email else ""
        tokens = [t for t in _tokens(name) + _tokens(email.split("@", 1)[0])
                  if len(t) >= _MIN_LEN and t not in _NOT_NAMES]
        if is_rep or domain.endswith(_JOVEO):
            self.keep.update(tokens)
            return
        self.people.update(tokens)
        if domain:
            self.add_domain(domain)

    def add_domain(self, domain: str) -> None:
        """A client's web domain (an attendee's, or a playbook evidence `account`)."""
        domain = (domain or "").strip().lower()
        label = registrable_label(domain) if domain else None
        if label and label not in _FREE_MAIL and not domain.endswith(_JOVEO):
            self.domains.update({domain, registrable_domain(domain)})
            self.companies.add(label)

    def add_filename(self, filename: str) -> None:
        """`20250409_acme_joveo_weekly_touchpoint_55861307.txt` names the account
        `acme`, and `20240808_joveo_for_globex_onboarding_call_1.txt` names `globex`. Only
        these two dated forms count; any other filename names no one reliably."""
        m = _DATED_ACCOUNT.match(filename or "") or _JOVEO_FOR.match(filename or "")
        if m:
            slug = m.group("slug").lower()
            if slug and slug not in _ALWAYS_KEEP:
                self.companies.add(slug.replace("_", " "))


def _alternation(words: Iterable[str]) -> str | None:
    words = sorted({w for w in words if w}, key=len, reverse=True)
    if not words:
        return None
    # A multi-word company ("jet corporate") may be written with a space, _ or nothing.
    parts = [r"[\s_]?".join(re.escape(p) for p in w.split(" ")) for w in words]
    return _L + "(?:" + "|".join(parts) + ")" + _R


class Masker:
    def __init__(self, names: NameLists, dictionary: frozenset[str] = frozenset()):
        keep = {k.lower() for k in names.keep}
        companies = {c for c in names.companies if len(c.replace(" ", "")) >= _MIN_LEN
                     and c not in keep}
        # A company that is an everyday word is hidden only when capitalised ("Summit").
        everyday = {c for c in companies if c in dictionary}
        rare = companies - everyday
        people = {p for p in names.people if p not in keep and p not in dictionary
                  and p not in companies}
        self._domains = re.compile(_alternation(names.domains), re.I) if names.domains else None
        r = _alternation(rare)
        self._rare = re.compile(r, re.I) if r else None
        e = _alternation(w.capitalize() for w in everyday)
        self._everyday = re.compile(e) if e else None
        # ...and in ANY case inside a DATED CALL FILENAME, where no one means the common word:
        # "20250409_summit_joveo_weekly" (a playbook's evidence `call` field is one). Only
        # there: applied to any underscore_word it turned the situation key
        # contract_sow_and_legal_review_coordination into ..._legal_client_... (2026-12-04).
        ids = sorted({w.replace(" ", "_") for w in everyday}, key=len, reverse=True)
        self._everyday_ids = (re.compile(r"(?<=_)(?:" + "|".join(map(re.escape, ids))
                                         + r")(?=_)", re.I) if ids else None)
        # People: in any case ("McDonald", "RYAN"). Safe because everyday words were taken out
        # of `people` above, and _L/_R keep a name from matching inside a longer word.
        p = _alternation(people)
        self._people = re.compile(p, re.I) if p else None
        self._keep_labels = keep
        self.counts = {"companies": len(companies), "people": len(people),
                       "domains": len(names.domains)}

    def text(self, s: str) -> str:
        if not s:
            return s
        s = _EMAIL.sub("[email]", s)
        if self._domains:
            s = self._domains.sub("[client]", s)
        if self._rare:
            s = self._rare.sub("[client]", s)
        if self._everyday:
            s = self._everyday.sub("[client]", s)
        if self._everyday_ids:
            s = _DATED_FILENAME.sub(lambda m: self._everyday_ids.sub("client", m.group(0)), s)
        if self._people:
            s = self._people.sub("[name]", s)
        s = _ANY_DOMAIN.sub(self._unknown_domain, s)
        return s

    def _unknown_domain(self, m: re.Match) -> str:
        label = registrable_label(m.group(0))
        return m.group(0) if label in self._keep_labels else "[client]"

    def obj(self, value: Any) -> Any:
        """Every string inside dicts, lists and tuples -- dict keys included, since a query
        can build JSON keyed by a client's name. Bytes become a placeholder."""
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, (list, tuple)):
            return [self.obj(v) for v in value]
        if isinstance(value, dict):
            return {self.obj(k) if isinstance(k, str) else k: self.obj(v)
                    for k, v in value.items()}
        if isinstance(value, (bytes, bytearray, memoryview)):
            return f"<{len(bytes(value))} bytes>"
        return value


def from_corpus(roots: Iterable[Path], *, dictionary: frozenset[str] | None = None,
                vocabulary: Iterable[str] = (), filenames: Iterable[str] = (),
                domains: Iterable[str] = ()) -> Masker:
    """A Masker built from every speakers.json sidecar and transcript filename under `roots`,
    plus `filenames` and `domains` the database knows (every call, every playbook evidence
    account) -- so a call whose files are not on this disk is still covered.

    `vocabulary`: words never to hide -- the server passes every word of the live situation
    keys, so the Brain's own terms (utm, ats, sow, review...) survive a client that happens
    to share a name with one."""
    names = NameLists()
    for word in vocabulary:
        names.keep.update(_tokens(word))
    for f in filenames:
        names.add_filename(f)
    for d in domains:
        names.add_domain(d)
    for root in roots:
        root = Path(root)
        if not root.is_dir():
            continue
        for sidecar in root.glob("*.speakers.json"):
            try:
                data = json.loads(sidecar.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            for sp in data.get("speakers") or []:
                names.add_speaker(sp.get("name") or "", sp.get("email") or "",
                                  bool(sp.get("is_rep")))
        for txt in root.glob("*.txt"):
            names.add_filename(txt.name)
    return Masker(names, load_dictionary() if dictionary is None else dictionary)


class NoMasking:
    """Used when a caller asks for client names (show_client_names=true)."""
    counts: dict = {}

    def text(self, s: str) -> str:
        return s

    def obj(self, value: Any) -> Any:
        if isinstance(value, (bytes, bytearray, memoryview)):
            return f"<{len(bytes(value))} bytes>"
        if isinstance(value, (list, tuple)):
            return [self.obj(v) for v in value]
        return value
