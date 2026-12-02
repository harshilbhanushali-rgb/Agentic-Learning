#!/usr/bin/env python3
"""Contamination funnel + account-diversity comparison for a fresh Naren pull. Read-only.

Runs EVERY corpus-hygiene filter this repo built during the 2026-08-16 contamination work
over recordings_pull_4yr/, then puts the surviving new-unique calls side by side with the
curated recordings/ corpus on the axis that actually matters (client-account diversity —
the metric no pipeline change has ever moved; new ACCOUNTS are the one input that moves it).

Filters applied, each with its provenance:
  interview   three independent signals, reported separately and combined with the
              VALIDATED rule (subject-shape OR (your_journey AND no client domain)):
              subject shape from fetch_avoma_meeting_meta.SUBJECT_HIRE, lexical markers
              from flag_interview_transcripts, structural roster shape (lone unresolved
              outsider) from the same file.
  internal    no non-joveo real-email domain anywhere on the roster (RTX Prep-class calls
              contribute zero client turns by construction).
  staff       repair_speaker_rosters' rule, applied IN MEMORY (this script never rewrites
              a sidecar): is_rep=false entries with an @joveo.com address are staff; names
              PROVEN Joveo elsewhere (an @joveo.com address on any meeting in either
              corpus, plus the recorded EXTRA_PROVEN set) whose `email` field is not an
              email are staff. Guards identical to the applied repair: a real client
              address is never overridden, unproven names are left alone.
  phantom     production parse_transcript with the (repaired) roster; calls contributing
              ZERO CLIENT turns are flagged (the 9-calls-of-pure-Unknown-Speaker class).

Account attribution is the SAME code path as every published diversity number
(flag_proper_noun_clusters.account_map via layer_b_arms.load_account_map), with sibling
domains collapsed over the UNION so both sides fold identically.

Any expert (2026-12-02): `--expert prateek` audits experts.yaml's pull_dir for him, parses with
HIS speaker name, counts overlap against HIS curated folder only (a Prateek call already in
Naren's corpus is still new for Prateek -- the Brain keeps different replies from it), and
writes artifacts/prateek_pull_audit.json. A KEEP call in which the parser finds no turn by the
expert is `expert_not_parsed` -- a speaker-name mismatch, caught before it yields an empty
Brain. A call whose subject is a Joveo hiring round (`is_hiring_round`) is `hiring_round` -- also
experts only: Prateek runs engineering hiring, and a candidate's gmail passed Naren's funnel. `--promote` then copies the KEEP calls into the expert's curated folder, never
overwriting; it refuses Naren, whose curated corpus no script changes.

Usage (from Brain/):
    ..\\.venv\\Scripts\\python.exe calibration/audit_naren_pull.py
    ..\\.venv\\Scripts\\python.exe calibration/audit_naren_pull.py --pull-dir recordings_pull_4yr
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from collections import Counter
from pathlib import Path
from typing import NamedTuple

if sys.path and sys.path[0] not in ("", "."):
    sys.path[0] = ""
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from calibration import ARTIFACTS_DIR
from calibration.fetch_avoma_meeting_meta import SUBJECT_HIRE
from calibration.flag_interview_transcripts import scan, PRIMARY_MARKER, NARRATION, NARRATION_MIN

EXTRA_PROVEN = {"kj"}  # repair_speaker_rosters' recorded extra, same evidence trail


class Targets(NamedTuple):
    pull_dir: Path
    overlap_dirs: tuple[Path, ...]   # an already-curated call for THIS expert is overlap
    curated_dir: Path                # where --promote copies KEEP calls
    out: Path
    speaker_name_lower: str


def targets(expert_key: str) -> Targets:
    from shared import experts
    e = experts.get(expert_key)
    return Targets(pull_dir=Path(e.pull_dir),
                   overlap_dirs=tuple(Path(d) for d in e.corpus_dirs),
                   curated_dir=Path(e.corpus_dirs[0]),
                   out=ARTIFACTS_DIR / f"{e.key}_pull_audit.json",
                   speaker_name_lower=e.speaker_name.strip().lower())


def promote(stems: list[str], pull: Path, curated: Path) -> int:
    """Copy each KEEP call (transcript + roster) into the curated folder; returns how many
    calls it copied anything for. A file already there is never replaced, so a re-run is
    safe. The ROSTER is copied LAST because the overlap check reads curated rosters: a call
    whose transcript landed but whose roster did not (interrupted copy) still counts as new
    on the next run, and that run copies only the missing roster."""
    curated.mkdir(parents=True, exist_ok=True)
    n = 0
    for stem in stems:
        copied = False
        for suffix in (".txt", ".speakers.json"):
            dst = curated / f"{stem}{suffix}"
            if not dst.exists():
                shutil.copyfile(pull / f"{stem}{suffix}", dst)
                copied = True
        n += copied
    return n


def promote_for_expert(expert_key: str, stems: list[str], pull: Path) -> int:
    """`pull` is the folder that was AUDITED (--pull-dir may override the registry's)."""
    if expert_key == "naren":
        raise SystemExit("--promote refuses naren: his curated corpus is the live Brain's "
                         "input and is changed by hand, deliberately, or not at all")
    return promote(stems, pull, targets(expert_key).curated_dir)


# Joveo's hiring-round invites: "<role> - <candidate> - R<n> ... | Joveo", "<role> | <candidate> |
# R<n>", "<role> - <candidate> - ..." for engineering/design roles, and reference checks. An
# expert who RUNS hiring (Prateek) has these on his calendar; a candidate's gmail makes the call
# look like a client call to Naren's funnel (99 of Prateek's rounds were kept, 2026-12-02).
# Client calls ABOUT the AI-interviewer product carry no round marker and do not match.
HIRING_ROUND = re.compile(
    r"(\s-\s*R\d+\b.*\|\s*Joveo\s*$)"
    r"|(\|\s*R\d+\s*$)"
    r"|(^\s*(SDE|Product Designer|Data Scien\w*|QA|Backend|Frontend|Full ?Stack)\b.*\s-\s.*\s-\s)"
    r"|(^\s*Reference Check\b)", re.I)


def is_hiring_round(subject: str | None) -> bool:
    return bool(HIRING_ROUND.search(subject or ""))


def move_out_hiring_rounds(curated: Path, excluded: Path, subjects: dict[str, str]) -> int:
    """Move curated calls whose OWN subject is a hiring round (transcript + roster) into
    `excluded`. Never deletes. Keyed on each call's subject, not on a keep list: curated calls
    are overlap on a re-run and are not re-audited."""
    n = 0
    for txt in sorted(curated.glob("*.txt")):
        if not is_hiring_round(subjects.get(txt.stem)):
            continue
        excluded.mkdir(parents=True, exist_ok=True)
        for suffix in (".txt", ".speakers.json"):
            src = curated / f"{txt.stem}{suffix}"
            if src.exists():
                shutil.move(str(src), str(excluded / src.name))
        n += 1
    return n


def verdict(*, interview: bool, internal: bool, n_client: int, n_expert: int,
            expert_key: str, hiring_round: bool = False) -> str:
    """The funnel's verdict for one call. `expert_not_parsed` (no turn by the expert, i.e. a
    speaker-name mismatch) is checked for NEW experts only: Naren's funnel stays exactly
    what produced recordings_pull_keep/ (applied to him it drops 2 of his 690 KEEP calls)."""
    if interview:
        return "interview"
    if internal:
        return "internal"
    if expert_key != "naren" and hiring_round:
        return "hiring_round"
    if n_client == 0:
        return "zero_client_turns"
    if expert_key != "naren" and n_expert == 0:
        return "expert_not_parsed"
    return "KEEP"


def parse_name(expert_key: str) -> str:
    """The speaker name the parser matches as the expert. Naren's stays .env's
    NAREN_SPEAKER_NAME, as before the registry; a new expert's comes from experts.yaml."""
    if expert_key == "naren":
        from config import load_config
        return load_config().naren_name_lower
    return targets(expert_key).speaker_name_lower


def sidecars(d: Path) -> dict[str, dict]:
    out = {}
    for f in sorted(d.glob("*.speakers.json")):
        out[f.name[: -len(".speakers.json")]] = json.loads(
            f.read_text(encoding="utf-8-sig"))
    return out


def real_email(e) -> bool:
    return isinstance(e, str) and "@" in e


def client_domains(speakers: list[dict]) -> Counter:
    doms = Counter()
    for s in speakers:
        e = str(s.get("email", "")).lower()
        if real_email(e) and not e.endswith("@joveo.com"):
            doms[e.split("@", 1)[1]] += 1
    return doms


def neff(counts: Counter) -> float:
    tot = sum(counts.values())
    if not tot:
        return 0.0
    return 1.0 / sum((c / tot) ** 2 for c in counts.values())


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--expert", default="naren", help="a key in experts.yaml")
    p.add_argument("--pull-dir", default=None, help="override the expert's pull_dir")
    p.add_argument("--baseline", default="recordings",
                   help="corpus the account-diversity report compares against")
    p.add_argument("--promote", action="store_true",
                   help="copy KEEP calls into the expert's curated folder (never naren)")
    a = p.parse_args()
    t = targets(a.expert)
    OUT = t.out
    a.pull_dir = a.pull_dir or str(t.pull_dir)

    from config import load_config
    from preprocessing.transcript_parser import parse_transcript
    from calibration.layer_b_arms import collapse_sibling_domains, load_account_map

    pull = Path(a.pull_dir)
    base = Path(a.baseline)
    manifest = json.loads((pull / "_manifest.json").read_text(encoding="utf-8-sig"))
    pull_side = sidecars(pull)
    base_side = sidecars(base)
    if a.expert == "naren":
        mine = base_side
    else:
        mine = {}
        for d in t.overlap_dirs:
            if d.exists():
                mine |= sidecars(d)

    base_uuids = {rec.get("meeting_uuid") for rec in mine.values()}
    # The quarantined interviews keep their sidecars too -- a re-pulled interview must
    # count as OVERLAP (already known and excluded), not as a new call.
    excl = Path("recordings_excluded_interviews")
    excl_uuids = ({rec.get("meeting_uuid") for rec in sidecars(excl).values()}
                  if excl.exists() else set())

    new = {s: rec for s, rec in pull_side.items()
           if rec.get("meeting_uuid") not in base_uuids | excl_uuids}
    overlap = len(pull_side) - len(new)
    print(f"[pull] {len(pull_side)} calls fetched; {overlap} overlap the existing corpora "
          f"({len(base_uuids)} curated + {len(excl_uuids)} quarantined); "
          f"{len(new)} are NEW", flush=True)

    # names proven Joveo anywhere in either corpus (the repair rule's evidence base)
    proven: set[str] = set(EXTRA_PROVEN)
    for rec in list(base_side.values()) + list(pull_side.values()):
        for s in rec.get("speakers", []):
            if str(s.get("email", "")).lower().endswith("@joveo.com"):
                proven.add(str(s.get("name", "")).strip().lower())

    cfg = load_config()
    funnel = Counter()
    rows: dict[str, dict] = {}
    for stem, rec in sorted(new.items()):
        speakers = rec.get("speakers", [])
        subject = (manifest.get(stem) or {}).get("subject") or ""
        cdoms = client_domains(speakers)

        subj_hit = bool(SUBJECT_HIRE.search(subject))
        text = (pull / f"{stem}.txt").read_text(encoding="utf-8-sig")
        markers = scan(text)
        lex_hit = PRIMARY_MARKER in markers
        narration = len(NARRATION.findall(text)) >= NARRATION_MIN
        non_rep = [s for s in speakers if not s.get("is_rep")]
        structural = (len(non_rep) == 1 and len(speakers) <= 3
                      and not real_email(non_rep[0].get("email", "")) if non_rep else False)
        interview = subj_hit or ((lex_hit or (structural and narration)) and not cdoms)

        # in-memory staff repair, exactly the applied rule's two guards
        repaired = []
        n_repaired = 0
        for s in speakers:
            e = str(s.get("email", "")).lower()
            nm = str(s.get("name", "")).strip().lower()
            s2 = dict(s)
            if not s.get("is_rep") and (
                    e.endswith("@joveo.com")
                    or (not real_email(e) and nm in proven)):
                s2["is_rep"] = True
                n_repaired += 1
            repaired.append(s2)

        internal = not cdoms and not interview

        turns = parse_transcript(str(pull / f"{stem}.txt"), cfg.joveo_speakers_lower,
                                 parse_name(a.expert), roster=repaired)
        n_client = sum(1 for tu in turns
                       if str(getattr(tu, "role", "")).upper().endswith("CLIENT"))
        n_unattr = sum(1 for tu in turns
                       if "UNATTRIBUTED" in str(getattr(tu, "role", "")).upper())
        n_expert = sum(1 for tu in turns
                       if str(getattr(tu, "role", "")).upper().endswith("NAREN"))

        v = verdict(interview=interview, internal=internal, n_client=n_client,
                    n_expert=n_expert, expert_key=a.expert,
                    hiring_round=is_hiring_round(subject))
        funnel[v] += 1
        if subj_hit:
            funnel["signal_subject"] += 1
        if lex_hit:
            funnel["signal_your_journey"] += 1
        if structural and narration:
            funnel["signal_structural"] += 1
        if n_repaired:
            funnel["calls_with_staff_repair"] += 1
        rows[stem] = {"subject": subject, "verdict": v,
                      "client_turns": n_client, "unattributed_turns": n_unattr,
                      "staff_entries_repaired": n_repaired,
                      "signals": {"subject": subj_hit, "your_journey": lex_hit,
                                  "structural": bool(structural and narration)},
                      "client_domain": (cdoms.most_common(1)[0][0] if cdoms else None)}

    keep = [s for s, r in rows.items() if r["verdict"] == "KEEP"]
    print(f"\n[funnel] of {len(new)} new calls: KEEP {len(keep)} | "
          f"interview {funnel['interview']} (subject {funnel['signal_subject']}, "
          f"your_journey {funnel['signal_your_journey']}, structural "
          f"{funnel['signal_structural']}) | internal {funnel['internal']} | "
          f"zero-client {funnel['zero_client_turns']} | hiring-round {funnel['hiring_round']} | "
          f"expert-not-parsed "
          f"{funnel['expert_not_parsed']} | staff repairs touched "
          f"{funnel['calls_with_staff_repair']} call(s)", flush=True)

    # ------- diversity, side by side, one attribution method ---------------------------
    base_acct, base_reason, _ = load_account_map(a.baseline)
    kept_acct_raw = {s: rows[s]["client_domain"] for s in keep if rows[s]["client_domain"]}
    union_raw = dict(base_acct) | kept_acct_raw
    union_acct, merges = collapse_sibling_domains(union_raw)
    base_c = Counter(union_acct[s] for s in base_acct)
    new_c = Counter(union_acct[s] for s in kept_acct_raw)
    uni_c = base_c + new_c
    new_accounts = sorted(set(new_c) - set(base_c), key=lambda d: -new_c[d])

    def line(lbl, c, extra=""):
        top = ", ".join(f"{d} {n}" for d, n in c.most_common(5))
        print(f"  {lbl:<26}{sum(c.values()):>6} calls{len(c):>7} accts"
              f"{neff(c):>9.1f} N_eff   top5: {top}{extra}")

    print(f"\n[diversity] sibling merges over the union: {merges or 'none'}")
    line("existing corpus", base_c)
    line("new KEEP (accounted)", new_c,
         extra=f"   (+{len(keep) - len(kept_acct_raw)} kept calls with no account)")
    line("union", uni_c)
    print(f"\n  NEW accounts not in the existing corpus: {len(new_accounts)}")
    for d in new_accounts[:25]:
        print(f"    {d:<34} {new_c[d]} call(s)")
    added_client_turns = sum(rows[s]["client_turns"] for s in keep)
    print(f"\n  CLIENT turns added by KEEP calls: {added_client_turns} "
          f"(existing corpus: 20,788)")

    OUT.write_text(json.dumps({
        "pull_dir": a.pull_dir, "n_pulled": len(pull_side), "n_overlap": overlap,
        "n_new": len(new), "funnel": dict(funnel), "n_keep": len(keep),
        "sibling_merges": merges,
        "diversity": {
            "existing": {"calls": sum(base_c.values()), "accounts": len(base_c),
                         "neff": neff(base_c), "top": base_c.most_common(10)},
            "new_keep": {"calls": sum(new_c.values()), "accounts": len(new_c),
                         "neff": neff(new_c), "top": new_c.most_common(10)},
            "union": {"calls": sum(uni_c.values()), "accounts": len(uni_c),
                      "neff": neff(uni_c), "top": uni_c.most_common(10)}},
        "new_accounts": {d: new_c[d] for d in new_accounts},
        "added_client_turns": added_client_turns,
        "rows": rows,
    }, indent=1, default=float), encoding="utf-8")
    print(f"\nwrote {OUT.name}.")
    if a.promote:
        n = promote_for_expert(a.expert, keep, Path(a.pull_dir))
        print(f"promoted {n} KEEP call(s) into {t.curated_dir}/ "
              f"({len(keep) - n} already there). No pull file was modified.")
        subjects = {stem: (rec or {}).get("subject") or "" for stem, rec in manifest.items()}
        excluded = t.curated_dir.parent / f"{a.expert}_excluded_hiring"
        moved = move_out_hiring_rounds(t.curated_dir, excluded, subjects)
        if moved:
            print(f"moved {moved} already-curated hiring round(s) out to {excluded}/ "
                  f"(not deleted)")
    else:
        print("Read-only: no corpus file was modified (--promote copies the KEEP calls).")


if __name__ == "__main__":
    main()
