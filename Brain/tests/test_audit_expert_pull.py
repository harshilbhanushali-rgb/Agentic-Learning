"""calibration/audit_naren_pull.py --expert: which folders an expert's audit reads and writes,
and that promoting the kept calls never overwrites a curated transcript."""
import json
from pathlib import Path

import pytest

from calibration import audit_naren_pull as audit

BRAIN = Path(__file__).resolve().parent.parent


def test_naren_targets_are_todays():
    t = audit.targets("naren")
    assert t.pull_dir == Path("recordings_pull_4yr")
    assert t.out.name == "naren_pull_audit.json"
    assert t.speaker_name_lower == "naren shankar"


def test_prateek_targets_are_his_own():
    t = audit.targets("prateek")
    assert t.pull_dir == Path("recordings_experts/prateek_pull")
    assert t.overlap_dirs == (Path("recordings_experts/prateek"),)
    assert t.curated_dir == Path("recordings_experts/prateek")
    assert t.out.name == "prateek_pull_audit.json"
    assert t.speaker_name_lower == "prateek mishra"


def _call(d: Path, stem: str, text: str = "x\n"):
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{stem}.txt").write_text(text, encoding="utf-8")
    (d / f"{stem}.speakers.json").write_text(json.dumps({"meeting_uuid": stem, "speakers": []}),
                                             encoding="utf-8")


def test_promote_copies_kept_calls_with_their_rosters(tmp_path):
    pull, cur = tmp_path / "pull", tmp_path / "cur"
    _call(pull, "a"); _call(pull, "b")
    n = audit.promote(["a"], pull, cur)
    assert n == 1
    assert (cur / "a.txt").exists() and (cur / "a.speakers.json").exists()
    assert not (cur / "b.txt").exists()


def test_promote_never_overwrites_a_curated_transcript(tmp_path):
    pull, cur = tmp_path / "pull", tmp_path / "cur"
    _call(pull, "a", "new text\n")
    _call(cur, "a", "curated text\n")
    assert audit.promote(["a"], pull, cur) == 0
    assert (cur / "a.txt").read_text(encoding="utf-8") == "curated text\n"


def test_promote_refuses_naren(tmp_path):
    # Naren's curated corpus is the live Brain's input; it is never changed by a script.
    with pytest.raises(SystemExit, match="naren"):
        audit.promote_for_expert("naren", ["a"], tmp_path)


# --- bug hunt 2026-12-02 ---------------------------------------------------------------

def test_naren_keeps_his_pre_registry_verdicts_and_speaker_name():
    # A no-flags run must reproduce naren_pull_audit.json: expert_not_parsed is a new-expert
    # check only (it dropped 2 of his 690 KEEP calls), and his speaker name stays the one in
    # .env (NAREN_SPEAKER_NAME), exactly as before the registry.
    assert audit.verdict(interview=False, internal=False, n_client=5, n_expert=0,
                         expert_key="naren") == "KEEP"
    assert audit.verdict(interview=False, internal=False, n_client=5, n_expert=0,
                         expert_key="prateek") == "expert_not_parsed"
    assert audit.verdict(interview=False, internal=False, n_client=0, n_expert=3,
                         expert_key="prateek") == "zero_client_turns"
    from config import load_config
    assert audit.parse_name("naren") == load_config().naren_name_lower


def test_promote_reads_the_folder_that_was_audited(tmp_path):
    other, cur = tmp_path / "pull_b", tmp_path / "cur"
    _call(other, "a", "audited text\n")
    assert audit.promote(["a"], other, cur) == 1
    assert (cur / "a.txt").read_text(encoding="utf-8") == "audited text\n"


def test_an_interrupted_promote_is_completed_by_a_rerun(tmp_path):
    # transcript copied, roster not (Ctrl-C between the two copies): the overlap check goes
    # by rosters, so the re-run sees the call as new and must finish it -- without
    # rewriting the transcript already there.
    pull, cur = tmp_path / "pull", tmp_path / "cur"
    _call(pull, "a", "pulled\n")
    cur.mkdir()
    (cur / "a.txt").write_text("pulled\n", encoding="utf-8")
    assert audit.promote(["a"], pull, cur) == 1
    assert (cur / "a.speakers.json").exists()


# --- hiring interviews an expert RUNS (2026-12-02) ---------------------------------------
# Prateek runs Joveo's engineering hiring rounds. A candidate's gmail reads as a client
# domain, so 99 rounds passed Naren's filter and built topics. Joveo's interview invites have
# a fixed title format; the rule keys on it. Naren's funnel is untouched.

@pytest.mark.parametrize("subject", [
    "SDE-II Backend - Alex Example - R2 (Programmatic Exercise) | Joveo",
    "SDE l - Sam Sample - R2 (Coding + DSA) | Joveo",
    "Product Designer (TAO) - Jordan Doe - R4 | Joveo",
    "Joveo: Product & Solutions Enablement Intern | Riya Test | R1",
    "Reference Check for Pat Placeholder from Joveo",
])
def test_hiring_rounds_are_recognised(subject):
    assert audit.is_hiring_round(subject)


@pytest.mark.parametrize("subject", [
    "iCims / Joveo - AI Interviewer",
    "Greenhouse x Joveo - AI Interviewer demo",
    "Joveo / CSOD Demo - Interview Scheduling, AI Interviewer, Hiring Event",
    "Joveo/KornFerry - Conversational AI, Candidate Nurture/Engage",
    "Probo Joveo sync up",
    "",
])
def test_client_calls_about_the_interview_product_are_not(subject):
    assert not audit.is_hiring_round(subject)


def test_hiring_rounds_are_dropped_for_experts_only():
    kw = dict(interview=False, internal=False, n_client=5, n_expert=5, hiring_round=True)
    assert audit.verdict(expert_key="prateek", **kw) == "hiring_round"
    assert audit.verdict(expert_key="naren", **kw) == "KEEP"


def test_hiring_rounds_already_curated_are_moved_out_by_their_own_title(tmp_path):
    # Curated calls count as overlap on a re-run and are never re-audited, so the move keys on
    # each curated call's OWN subject -- never on "not in this run's keep list", which would
    # move every curated call out.
    cur, excl = tmp_path / "cur", tmp_path / "excl"
    _call(cur, "client"); _call(cur, "round"); _call(cur, "no_subject")
    subjects = {"client": "iCims / Joveo - AI Interviewer",
                "round": "SDE l - Sam Sample - R2 (Coding + DSA) | Joveo"}
    assert audit.move_out_hiring_rounds(cur, excl, subjects) == 1
    assert (cur / "client.txt").exists() and (cur / "no_subject.txt").exists()
    assert not (cur / "round.txt").exists() and not (cur / "round.speakers.json").exists()
    assert (excl / "round.txt").exists() and (excl / "round.speakers.json").exists()
    assert audit.move_out_hiring_rounds(cur, excl, subjects) == 0      # idempotent
