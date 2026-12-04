"""Hide client names -- and every other person's name -- in what the Brain MCP hands out.

Course material leaves Joveo: Claude writes it into Honen, an outside company's product, and
learners may be anyone. So by default (decided 2026-12-04):

  * email addresses                         -> [email]
  * any web domain that is not an industry  -> [client]
    name or Joveo's ("acmeco.com")
  * call filenames ("20240625_acme_...")     -> [call 2024-06-25]
  * client company names                    -> [client]
  * people's names, Joveo staff included,   -> [name]
    except the three experts

HOW A NAME IS RECOGNISED -- judged word by word, from five sources:

  1. Every attendee list (`<stem>.speakers.json`): names, emails, email domains.
  2. Every speaker line of every transcript: the name as the transcript writes it.
  3. Every call filename, in any shape: its words that are not ordinary words.
  4. The playbooks' evidence domains (passed in by the server from the database).
  5. THE NET: a capitalised word that the transcripts themselves almost never write in
     lowercase. Ordinary words turn up in lowercase somewhere in ~2,800 transcripts; names
     do not. This catches what no list holds -- a client named only in speech, a colleague
     mentioned in passing, a transcriber's misspelling ("Aviante"), a city.

What is NEVER hidden: the experts (Naren, Prateek, Paul), Joveo and its MOJO products, the
industry a course must be able to name (job boards, ATS and HR-tech vendors, platforms and
tools), languages, countries, months and days, recruiting jargon, and every word of the
Brain's own situation names.

MEASURED 2026-12-04 against the 442 terms the first two course builds had to remove by hand
(Brain/brain_mcp/README.md has the numbers). Still best effort: a name that is also an
ordinary word (Will, Grant, Chase) stays visible, and so does an unknown ALL-CAPS acronym.
"""
from __future__ import annotations

import collections
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

# -- what is never hidden --------------------------------------------------------------------

EXPERT_NAMES = {"naren", "shankar", "prateek", "pratik", "prateik", "mishra", "paul", "bacon"}
# MOJO is Joveo's product family (MOJO Pro, MOJO Engage...), not a client.
# ...and how the transcriber hears "Joveo" (Jobio, Jovial).
JOVEO_NAMES = {"joveo", "jovio", "jovia", "joveos", "jobio", "jobeo", "javeo", "joviyo",
               "jovial", "mojo"}
# The INDUSTRY a course has to be able to name. Their people attend some calls (publisher and
# partner calls), so their domains look exactly like a client's: measured 2026-12-04, Indeed,
# ZipRecruiter, LinkedIn, Workday, iCIMS, Bullhorn, SAP and Google were all being hidden.
INDUSTRY_NAMES = {
    # job boards, publishers, programmatic
    "indeed", "ziprecruiter", "linkedin", "glassdoor", "monster", "careerbuilder", "craigslist",
    "snagajob", "jooble", "adzuna", "talent", "appcast", "pandologic", "recruitics", "dice",
    "handshake", "simplyhired", "jobcase", "neuvoo", "stepstone", "reed", "totaljobs", "seek",
    "naukri", "xing", "jobget", "upward", "wayup", "builtin", "hireology", "joblift", "jobrapido",
    "facebook", "instagram", "meta", "google", "youtube", "tiktok", "reddit", "twitter", "bing",
    "microsoft", "snapchat", "spotify", "pandora", "nextdoor", "whatsapp", "telegram", "twilio",
    "recruit", "programmatic", "jobtarget", "ladders", "hcareers", "allhealthcarejobs",
    # ATS, CRM, HR tech
    "workday", "greenhouse", "lever", "icims", "taleo", "oracle", "successfactors", "sap",
    "bullhorn", "jobvite", "smartrecruiters", "avature", "phenom", "paradox", "eightfold",
    "beamery", "workable", "ukg", "kronos", "adp", "ceridian", "dayforce", "cornerstone",
    "jazzhr", "breezy", "teamtailor", "recruitee", "pinpoint", "fountain", "hirevue", "sense",
    "radancy", "talentegy", "clinch", "yello", "gem", "salesforce", "hubspot", "dynamics",
    "servicenow", "persona", "calendly", "zoom", "slack", "teams", "outlook", "gmail", "avoma",
    "gong", "tableau", "looker", "snowflake", "bigquery", "segment", "hotjar", "amazon", "aws",
    "olivia", "textio", "hirequest", "jobpixel", "talroo", "paychex", "tempworks", "bamboohr",
    "gusto", "rippling", "deel", "namely", "paycom", "paylocity", "bullhorn's", "joblink",
}
# Tools and technology a lesson may name.
TECH_NAMES = {
    "openai", "chatgpt", "gpt", "gemini", "claude", "anthropic", "llama", "copilot", "bard",
    "excel", "powerpoint", "powerbi", "word", "sharepoint", "onedrive", "azure", "gcp", "okta",
    "android", "iphone", "ios", "chrome", "safari", "firefox", "edge", "python", "javascript",
    "java", "json", "xml", "csv", "sftp", "ftp", "api", "apis", "sdk", "oauth", "saml", "sso",
    "jira", "confluence", "notion", "figma", "canva", "docusign", "adobe", "wordpress",
    "shopify", "zapier", "webflow", "github", "postman", "swagger", "kafka", "redshift",
    "datadog", "mixpanel", "matomo", "hotjar", "gtm", "pixel", "webhook", "webhooks",
    "whatsapp", "imessage", "sms", "mms", "rcs", "ivr", "voip", "google's", "facebook's",
}
GEO_LANG_CAL = {
    # months and days
    "january", "february", "march", "april", "may", "june", "july", "august", "september",
    "october", "november", "december", "monday", "tuesday", "wednesday", "thursday", "friday",
    "saturday", "sunday", "christmas", "thanksgiving", "diwali", "easter", "ramadan",
    # languages and nationalities
    "english", "spanish", "french", "german", "portuguese", "italian", "dutch", "japanese",
    "chinese", "mandarin", "cantonese", "hindi", "arabic", "korean", "polish", "russian",
    "turkish", "vietnamese", "tagalog", "filipino", "thai", "swedish", "norwegian", "danish",
    "finnish", "greek", "hebrew", "czech", "hungarian", "romanian", "ukrainian", "malay",
    "indonesian", "bengali", "tamil", "telugu", "marathi", "gujarati", "punjabi", "urdu",
    "kannada", "malayalam", "american", "americans", "british", "canadian", "mexican",
    "brazilian", "indian", "european", "australian", "asian", "african", "latin", "latino",
    "hispanic", "irish", "scottish", "welsh", "swiss", "belgian", "austrian", "argentinian",
    "colombian", "chilean", "peruvian", "nigerian", "kenyan", "egyptian", "emirati", "saudi",
    # countries and regions
    "america", "usa", "us", "uk", "canada", "mexico", "brazil", "argentina", "chile", "colombia",
    "peru", "india", "china", "japan", "korea", "singapore", "malaysia", "indonesia",
    "philippines", "vietnam", "thailand", "australia", "zealand", "germany", "france", "spain",
    "portugal", "italy", "netherlands", "belgium", "switzerland", "austria", "poland", "ireland",
    "england", "scotland", "wales", "britain", "sweden", "norway", "denmark", "finland",
    "greece", "turkey", "israel", "uae", "dubai", "emirates", "qatar", "egypt", "nigeria",
    "kenya", "africa", "europe", "asia", "apac", "emea", "latam", "nordics", "benelux", "dach",
    "middle", "east", "west", "north", "south", "pacific", "atlantic", "caribbean", "romania",
    "czechia", "hungary", "ukraine", "russia", "pakistan", "bangladesh", "lanka", "nepal",
    "texas", "california", "florida", "york", "states", "united", "kingdom",
}
# Recruiting and marketing jargon that is not in an English dictionary.
JARGON = {
    "ats", "crm", "utm", "uat", "qbr", "mbr", "wbr", "msa", "sow", "rpo", "msp", "vms", "poc",
    "kpi", "kpis", "sla", "slas", "roi", "cpa", "cpc", "cph", "cpl", "cpap", "cpm", "ctr", "cvr",
    "rfp", "rfi", "nda", "okr", "okrs", "seo", "sem", "ppc", "eeo", "ofccp", "gdpr", "ccpa",
    "hris", "hcm", "ta", "tam", "saas", "b2b", "b2c", "smb", "smbs", "faq", "faqs", "csm",
    "csms", "ae", "sdr", "jd", "jds", "req", "reqs", "requisition", "requisitions", "onboarding",
    "offboarding", "kickoff", "touchpoint", "touchpoints", "walkthrough", "standup", "catchup",
    "followup", "recap", "webinar", "microsite", "microsites", "chatbot", "chatbots", "backend",
    "frontend", "dashboard", "dashboards", "workflow", "workflows", "geo", "geos", "geofence",
    "retargeting", "remarketing", "programmatic", "omnichannel", "upsell", "cross-sell",
    "cms", "ams", "cv", "cvs", "id", "ids", "url", "urls", "po", "pos", "sop", "sops", "qa",
    "eta", "ui", "ux", "mfa", "pii", "fedramp", "soc", "hipaa", "internet", "lifecycle",
    "workstream", "workstreams", "editability", "onsite", "offsite", "inmail", "inmails",
    "appsflyer", "cto", "ceo", "cfo", "coo", "cmo", "cio", "cpo", "chro", "vp", "svp", "evp",
    "hrbp", "liaison", "liaisons",
    # interjections the transcripts rarely write in lowercase
    "gotcha", "yep", "yup", "nope", "alrighty", "hmm", "mhm", "uh", "um", "wow", "oops", "hey",
    "cheers", "kudos", "bye", "ok", "okay", "yeah", "awesome", "cool",
}
_ALWAYS_KEEP = EXPERT_NAMES | JOVEO_NAMES | INDUSTRY_NAMES | TECH_NAMES | GEO_LANG_CAL | JARGON

# Mail providers, not employers: an attendee on gmail names no company.
_FREE_MAIL = {"gmail", "googlemail", "yahoo", "outlook", "hotmail", "icloud", "aol", "live",
              "msn", "protonmail", "proton", "me", "mail", "ymail", "gmx", "zoho", "rediffmail"}
_PUBLIC_SUFFIX_HEADS = {"co", "com", "net", "org", "ac", "gov", "edu"}
_JOVEO = ("joveo.com",)
_MIN_LEN = 3
# Not names, though they show up in name fields and speaker lines.
_NOT_NAMES = {"the", "and", "team", "admin", "info", "hr", "recruiting", "talent", "careers",
              "jobs", "hiring", "notetaker", "assistant", "meeting", "room", "phone", "guest",
              "speaker", "unknown", "user", "host", "call", "conference", "dial", "iphone"}

# -- patterns ----------------------------------------------------------------------------------

# Bounded and anchored, so a long unbroken blob (base64 in a SQL result) cannot make it crawl.
_EMAIL = re.compile(r"(?<![\w.%+-])[\w.%+-]{1,64}@[\w-]{1,63}(?:\.[\w-]{1,63}){0,8}\.[A-Za-z]{2,24}")
_SPLIT = re.compile(r"[\W\d_]+")          # name -> words, accented letters kept
# One word of running text. `_` splits words, so "Jovio_indeed" is judged as Jovio + indeed.
_WORD = re.compile(r"[^\W\d_](?:[^\W_]|['’])*")
# A word is judged by what comes before its apostrophe: "Uber's" by "Uber", "I'm" by "I".
_APOSTROPHE = re.compile(r"['’]")
# "IDs", "URLs", "ATSs": acronyms in the plural, not capitalised words.
_ACRONYM = re.compile(r"[A-Z0-9]{2,}s?")
_SUFFIXES = ("abilities", "ability", "ations", "ation", "ings", "ing", "ers", "er", "ies",
             "ied", "es", "ed", "ly", "ity", "s")
_DATED_FILENAME = re.compile(r"(?<![^\W_])(\d{4})(\d{2})(\d{2})[_-][\w-]+")
_ANY_DOMAIN = re.compile(
    r"(?<![\w@.-])(?:[a-z0-9-]+\.)+(?:com|io|ai|net|org|co|us|uk|in|de|fr|au|ca|nl|jp|sg|es|it"
    r"|br|mx|ie|ch|se|no|dk|fi|be|at|pl|nz|za|ae|hk|cn|kr|tech|app|jobs|careers|work|global|biz"
    r"|edu|gov|mil|info|health|dev|cloud|xyz|me|tv|eu|ly|online|site|store|solutions|agency"
    r"|group|company|digital|network|systems|services|media)"
    r"(?:\.[a-z]{2})?(?![\w-])", re.I)
# A client's own page on an ATS or job-board host: "acmeco.icims.com", "boards.greenhouse.io/acmeco".
_GENERIC_SUBDOMAINS = {"www", "careers", "career", "jobs", "job", "apply", "boards", "app", "my",
                       "portal", "hire", "recruiting", "talent", "mail", "api", "sandbox",
                       "secure", "login", "en", "static", "cdn", "help", "support", "docs", "go",
                       "info", "job-boards", "uat", "staging", "test"}
_VENDOR_PATH = re.compile(
    r"(?<![\w.-])((?:job-)?boards\.greenhouse\.io|jobs\.lever\.co|apply\.workable\.com"
    r"|jobs\.ashbyhq\.com|jobs\.smartrecruiters\.com|[\w-]{1,63}\.myworkdayjobs\.com"
    r"(?:/[\w-]{1,63})?)/([\w.%-]{1,200})", re.I)
_DATED_ACCOUNT = re.compile(r"^\d{8}_(?P<slug>.+?)_joveo_")
_JOVEO_FOR = re.compile(r"^\d{8}_joveo_for_(?P<slug>[a-z0-9]+)_", re.I)
_HASH = re.compile(r"^[0-9a-f]{6,}$")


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
    """Everyday words: the ALL-LOWERCASE entries of the system word list (its capitalised
    entries are proper nouns). Empty when the file is missing."""
    try:
        return frozenset(w.strip() for w in path.read_text(errors="ignore").splitlines()
                         if w.strip().islower())
    except OSError:
        return frozenset()


# -- the name lists -----------------------------------------------------------------------------

@dataclass
class NameLists:
    companies: set[str] = field(default_factory=set)       # "acmeco", "wells fargo"
    account_slugs: set[str] = field(default_factory=set)   # named as THE account of a call
    filename_words: set[str] = field(default_factory=set)  # every word of every filename
    people: set[str] = field(default_factory=set)          # "jane", "roe"
    keep: set[str] = field(default_factory=lambda: set(_ALWAYS_KEEP))

    def add_speaker(self, name: str, email: str, is_rep: bool) -> None:
        """An attendee. Everyone's name is hidden except the experts' -- Joveo staff too: a
        course has no reason to name a colleague. Only a client's domain names a company."""
        email = (email or "").strip().lower()
        domain = email.split("@", 1)[1] if "@" in email else ""
        self.add_person(name)
        self.add_person(email.split("@", 1)[0])
        if domain and not is_rep:
            self.add_domain(domain)

    def add_person(self, label: str) -> None:
        """A person's name as any source writes it ("Roe, Jane", "jane.roe", a speaker line)."""
        self.people.update(t for t in _tokens(label)
                           if len(t) >= _MIN_LEN and t not in _NOT_NAMES)

    def add_domain(self, domain: str) -> None:
        domain = (domain or "").strip().lower()
        label = registrable_label(domain) if domain else None
        if label and label not in _FREE_MAIL and not domain.endswith(_JOVEO):
            self.companies.add(label)

    def add_filename(self, filename: str) -> None:
        """Every call filename. Its account slot (`<account>_joveo_...`, `joveo_for_<account>_`)
        names the client outright; its other words are kept as candidates, hidden when they
        are not ordinary words -- client names turn up in every filename shape
        (`joveo_<client>_contract`, `<client>_partnership`, names of people)."""
        stem = (filename or "").rsplit("/", 1)[-1]
        stem = stem[:-4] if stem.lower().endswith(".txt") else stem
        # Any separator counts ("20240625-acme-joveo-call", "Acme Call 2024-06-25").
        stem = re.sub(r"[^A-Za-z0-9]+", "_", stem).strip("_")
        m = _DATED_ACCOUNT.match(stem) or _JOVEO_FOR.match(stem)
        if m:
            slug = m.group("slug").lower()
            if slug and slug not in self.keep:
                self.account_slugs.add(slug.replace("_", " "))
        for w in stem.split("_"):
            w = w.lower()
            if w.isalpha() and len(w) >= _MIN_LEN and not _HASH.match(w):
                self.filename_words.add(w)


# -- what counts as an ordinary word --------------------------------------------------------------

@dataclass
class Casing:
    """How the transcripts write each word MID-SENTENCE: in lowercase, or capitalised.
    Sentence-initial words are skipped -- every word is capitalised there, so only the middle
    of a sentence tells a name ("asked Hazel") from an ordinary word ("asked him")."""
    lower: collections.Counter = field(default_factory=collections.Counter)
    upper: collections.Counter = field(default_factory=collections.Counter)

    def add_text(self, text: str) -> None:
        text = text or ""
        prev_end = 0
        for m in _WORD.finditer(text):
            between = text[prev_end:m.start()]
            starts_sentence = prev_end == 0 or any(c in ".?!:" for c in between)
            prev_end = m.end()
            if starts_sentence:
                continue
            w = _APOSTROPHE.split(m.group(0), 1)[0]
            if len(w) < 2:
                continue
            if w.islower():
                self.lower[w] += 1
            elif w[0].isupper() and not _ACRONYM.fullmatch(w):
                self.upper[w.lower()] += 1

    def ordinary(self, min_lower: int = 2, share: float = 0.2) -> set[str]:
        """Words written in lowercase often enough that they are not names."""
        return {w for w, n in self.lower.items()
                if n >= min_lower and n >= share * (n + self.upper.get(w, 0))}

    def names(self, min_upper: int = 3, share: float = 0.2) -> set[str]:
        """Words written capitalised mid-sentence and (almost) never in lowercase: names,
        whatever a dictionary says ("hazel" and "ivy" are plants in the system word list)."""
        return {w for w, n in self.upper.items()
                if n >= min_upper and self.lower.get(w, 0) < share * (n + self.lower.get(w, 0))}


# -- the masker ---------------------------------------------------------------------------------

class Masker:
    def __init__(self, names: NameLists, everyday: Iterable[str] = frozenset(), *,
                 spoken: Iterable[str] | None = None, net: bool = True):
        """`everyday`: ordinary words (dictionary + the transcripts' own lowercase words).
        `spoken`: only the transcripts' own lowercase words (defaults to `everyday`); a KNOWN
        person is let through only for these -- the dictionary vouching is not enough, since
        it lists names like "hazel" and "ivy" as plants.
        `net`: hide any capitalised word that is not ordinary (rule 5 above)."""
        self._keep = {k.lower() for k in names.keep}
        self._everyday = frozenset(everyday) - self._keep
        spoken = self._everyday if spoken is None else frozenset(spoken) - self._keep
        ordinary = self._everyday
        companies = ({c for c in names.companies | names.account_slugs if c not in self._keep}
                     | {w for w in names.filename_words
                        if w not in ordinary and w not in self._keep})
        single = {c for c in companies if " " not in c and len(c) >= _MIN_LEN}
        self._rare_co = {c for c in single if c not in ordinary}
        self._plain_co = single - self._rare_co           # hidden only when capitalised
        # A multi-word name counts only if one of its words is name-like on its own, so a
        # call titled "conversational_ai_joveo_demo" does not make "conversational AI" a client.
        multi = sorted({c for c in companies if " " in c
                        and any(len(w) >= _MIN_LEN and w not in ordinary and w not in self._keep
                                for w in c.split())}, key=len, reverse=True)
        self._multi = (re.compile(r"(?<![^\W_])(?:" + "|".join(
            r"[\s_]?".join(map(re.escape, c.split())) for c in multi) + r")(?![^\W_])", re.I)
            if multi else None)
        people = {p for p in names.people
                  if p not in self._keep and p not in spoken and p not in single}
        self._people_rare = {p for p in people if p not in ordinary}   # hidden in any case
        self._people_cased = people - self._people_rare                # hidden when capitalised
        self._net = net
        self.counts = {"companies": len(companies), "people": len(people),
                       "ordinary_words": len(ordinary)}

    def _ordinary(self, key: str, starts_sentence: bool) -> bool:
        """An ordinary word -- or, at the START of a sentence only, an ordinary word with an
        ending ("Dismissing", "Liaisons"). Mid-sentence, a capitalised word with an ending is a
        surname built from an ordinary word (Browning, Sanders), so it is not rescued."""
        if key in self._everyday:
            return True
        if not starts_sentence:
            return False
        for suf in _SUFFIXES:
            if key.endswith(suf) and len(key) - len(suf) >= _MIN_LEN:
                stem = key[:-len(suf)]
                if stem in self._everyday or stem + "e" in self._everyday or \
                        (suf in ("ies", "ied") and stem + "y" in self._everyday):
                    return True
        return False

    def _is_name(self, key: str, titled: bool, shouty: bool, starts_sentence: bool) -> str | None:
        """"[client]", "[name]" or None for one word, already lower-cased as `key`."""
        if key in self._keep:
            return None
        if key in self._rare_co or (key in self._plain_co and (titled or shouty)):
            return "[client]"
        if key in self._people_rare or (key in self._people_cased and (titled or shouty)):
            return "[name]"
        if self._net and titled and len(key) >= _MIN_LEN and \
                not self._ordinary(key, starts_sentence):
            return "[name]"
        return None

    def _word(self, w: str, starts_sentence: bool) -> str:
        parts = _APOSTROPHE.split(w, 1)
        base, suffix = parts[0], w[len(parts[0]):]
        if not base:
            return w
        # "D'Souza", "O'Brien": a one- or two-letter prefix, judged by the name after it.
        if len(base) <= 2 and len(parts) == 2:
            tail = _APOSTROPHE.split(parts[1], 1)[0]
            if len(tail) >= _MIN_LEN and tail[0].isupper():
                hit = self._is_name(tail.lower(), True, False, False)
                if hit:
                    return hit
            return w
        titled = base[0].isupper() and not _ACRONYM.fullmatch(base)
        # A known company or person written in capitals ("TARGET said").
        shouty = base.isupper() and len(base) >= 4
        hit = self._is_name(base.lower(), titled, shouty, starts_sentence)
        return hit + suffix if hit else w

    def _words(self, s: str) -> str:
        out, prev = [], 0
        for m in _WORD.finditer(s):
            starts_sentence = prev == 0 or any(c in ".?!:\n" for c in s[prev:m.start()])
            out.append(s[prev:m.start()])
            out.append(self._word(m.group(0), starts_sentence))
            prev = m.end()
        out.append(s[prev:])
        return "".join(out)

    def _domain(self, m: re.Match) -> str:
        """A client's domain -> [client]. A kept host (an ATS, a job board, Joveo) stays, but
        a client's own subdomain on it does not: "acmeco.icims.com" -> "[client].icims.com"."""
        d = m.group(0)
        labels = d.lower().split(".")
        i = _registrable_index(labels)
        if i is None or labels[i] not in self._keep:
            return "[client]"
        if any(s not in _GENERIC_SUBDOMAINS and s not in self._keep for s in labels[:i]):
            return "[client]." + ".".join(d.split(".")[i:])
        return d

    def text(self, s: str) -> str:
        if not s:
            return s
        s = _EMAIL.sub("[email]", s)
        s = _DATED_FILENAME.sub(lambda m: f"[call {m[1]}-{m[2]}-{m[3]}]", s)
        s = _VENDOR_PATH.sub(lambda m: f"{m[1]}/[client]", s)
        s = _ANY_DOMAIN.sub(self._domain, s)
        if self._multi:
            s = self._multi.sub("[client]", s)
        return self._words(s)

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


# -- building it from the corpus ------------------------------------------------------------------

# Bump whenever how the scan counts changes, so an old cache is rebuilt, not trusted.
_SCAN_VERSION = "3"


def _corpus_fingerprint(files: list[Path]) -> str:
    stats = [f.stat() for f in files]
    return (f"v{_SCAN_VERSION}:{len(files)}:{sum(s.st_size for s in stats)}:"
            f"{max((s.st_mtime for s in stats), default=0):.0f}")


def _scan_transcripts(files: list[Path], cache: Path | None
                      ) -> tuple[set[str], set[str], list[str]]:
    """(the transcripts' ordinary words, their capitalised-only words, every speaker line),
    cached on disk by the corpus's fingerprint -- the scan reads every transcript once, then
    never again until the corpus changes. The cache holds names, so it lives only in a
    git-ignored path."""
    fp = _corpus_fingerprint(files)
    if cache and cache.is_file():
        try:
            data = json.loads(cache.read_text(encoding="utf-8"))
            if (isinstance(data, dict) and data.get("fingerprint") == fp
                    and all(isinstance(data.get(k), list) for k in ("ordinary", "names", "speakers"))):
                return ({str(w) for w in data["ordinary"]}, {str(w) for w in data["names"]},
                        [str(s) for s in data["speakers"]])
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass  # a damaged cache is rebuilt, never trusted
    casing, speakers, skipped = Casing(), set(), False
    for f in files:
        try:
            raw = f.read_text(encoding="utf-8-sig", errors="ignore")
        except OSError:
            skipped = True
            continue
        for seg in re.split(r"\n\s*\n", raw.replace("\r\n", "\n")):
            lines = [ln.strip() for ln in seg.strip().splitlines() if ln.strip()]
            if len(lines) < 2:
                continue
            speakers.add(lines[0])
            casing.add_text(" ".join(lines[1:]))
    ordinary, cased = casing.ordinary(), casing.names()
    # A scan that missed a file is used this once but never cached: cached, it would stand in
    # for the whole corpus until the corpus next changed.
    if cache and not skipped:
        try:
            cache.write_text(json.dumps({"fingerprint": fp, "ordinary": sorted(ordinary),
                                         "names": sorted(cased), "speakers": sorted(speakers)}),
                             encoding="utf-8")
        except OSError:
            pass
    return ordinary, cased, sorted(speakers)


def from_corpus(roots: Iterable[Path], *, dictionary: frozenset[str] | None = None,
                vocabulary: Iterable[str] = (), filenames: Iterable[str] = (),
                domains: Iterable[str] = (), cache: Path | None = None) -> Masker:
    """A Masker built from every attendee list, transcript and filename under `roots`, plus
    the `filenames` and `domains` the database knows. `vocabulary`: words never to hide (the
    server passes the live situation keys)."""
    names = NameLists()
    for word in vocabulary:
        names.keep.update(_tokens(word))
    txt_files: list[Path] = []
    for root in roots:
        root = Path(root)
        if not root.is_dir():
            continue
        for sidecar in root.glob("*.speakers.json"):
            try:
                data = json.loads(sidecar.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            speakers = data.get("speakers") if isinstance(data, dict) else None
            for sp in speakers if isinstance(speakers, list) else []:
                if isinstance(sp, dict):
                    names.add_speaker(str(sp.get("name") or ""), str(sp.get("email") or ""),
                                      bool(sp.get("is_rep")))
                elif isinstance(sp, str):
                    names.add_person(sp)
        for txt in root.glob("*.txt"):
            txt_files.append(txt)
            names.add_filename(txt.name)
    for f in filenames:
        names.add_filename(f)
    for d in domains:
        names.add_domain(d)
    ordinary, cased, speakers = (_scan_transcripts(txt_files, cache) if txt_files
                                 else (set(), set(), []))
    for label in speakers:
        names.add_person(label)
    # The transcripts decide first; the dictionary only vouches for words they rarely use
    # (generated text's "Dismissing"). It lists many names as obscure lowercase words (tom,
    # hazel, ivy) -- with it trusted, ~1,600 name mentions got through (measured 2026-12-04)
    # -- so its own first-name list and every word the transcripts write only capitalised
    # are taken back out. A name that really is an ordinary word (will, mark) stays
    # ordinary through the transcripts' own lowercase use.
    words = load_dictionary() if dictionary is None else dictionary
    everyday = (words - load_first_names() - cased) | ordinary
    return Masker(names, everyday, spoken=ordinary)


def load_first_names(path: Path = Path("/usr/share/dict/propernames")) -> frozenset[str]:
    try:
        return frozenset(w.strip().lower() for w in path.read_text(errors="ignore").splitlines()
                         if w.strip())
    except OSError:
        return frozenset()


class NoMasking:
    """Used when a caller asks for names (show_client_names=true)."""
    counts: dict = {}

    def text(self, s: str) -> str:
        return s

    def obj(self, value: Any) -> Any:
        if isinstance(value, (bytes, bytearray, memoryview)):
            return f"<{len(bytes(value))} bytes>"
        if isinstance(value, (list, tuple)):
            return [self.obj(v) for v in value]
        return value
