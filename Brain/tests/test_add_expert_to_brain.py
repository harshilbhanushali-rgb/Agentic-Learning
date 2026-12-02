"""ops/add_expert_to_brain.py: what an expert's artifacts turn into, and the refusals that keep
Naren's rows and production out of reach. The database path itself is exercised by `plan`,
which does the full insert inside a transaction and rolls it back."""
import importlib.util
import sys
from pathlib import Path

import pytest

BRAIN = Path(__file__).resolve().parent.parent


def _load():
    spec = importlib.util.spec_from_file_location("add_expert_to_brain",
                                                  BRAIN / "ops" / "add_expert_to_brain.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["add_expert_to_brain"] = mod
    spec.loader.exec_module(mod)
    return mod


def _row(key, coachable=True, kind="scenario"):
    return {"scenario_key": key, "primary_topic": "ungrouped", "business_description": "d",
            "keyphrases": ["k"], "soft_skills": [], "bloom_level": "apply",
            "is_coachable": coachable, "cluster_kind": kind, "support_calls": 3,
            "support_clauses": 4, "call_coverage": 0.1, "triage_verdict": None,
            "adjudication_reason": None}


def _pair(call, turn, key):
    return {"call_filename": call, "turn_index": str(turn), "scenario_key": key,
            "scenario_keys": [key], "trigger_text": f"t{turn}", "response_text": f"r{turn}"}


def _doc(key, collapsed=False):
    return {"scenario": key, "arm": "real", "n_evidence": "5",
            "playbook": {"situation_signature": "s", "key_moves": [{"move": "m"}]},
            "snap_log": {"schema_collapsed": collapsed}}


def _arts(**over):
    a = {"scen": {"rows": [_row("paul:a"), _row("paul:sink", False, "mechanics"),
                           _row("paul:old", False, "retired")],
                  "taxonomy_arm": "paul_base36", "retired": ["paul:old"]},
         "lb": {"pairs": [_pair("c1.txt", 3, "paul:a"), _pair("c1.txt", 5, "paul:sink")]},
         "pb": {"identity": {"seed": 42}, "documents": {
             "paul:a::real": _doc("paul:a")}}}
    a.update(over)
    return a


def test_refuses_naren():
    mod = _load()
    with pytest.raises(mod.Refused, match="naren"):
        mod.expert_or_refuse("naren")


def test_every_topic_and_exchange_lands_but_only_coachable_topics_get_playbooks():
    rows = _load().build_rows("paul", _arts())
    assert [r["scenario_key"] for r in rows["scenarios"]] == ["paul:a", "paul:sink", "paul:old"]
    assert [p["turn_index"] for p in rows["pairs"]] == [3, 5]        # ints, not strings
    assert rows["coachable"] == ["paul:a"]
    assert [p["scenario_key"] for p in rows["playbooks"]] == ["paul:a"]


def test_collapsed_playbooks_are_excluded_and_counted():
    a = _arts(pb={"identity": {}, "documents": {"paul:a::real": _doc("paul:a", collapsed=True)}})
    rows = _load().build_rows("paul", a)
    assert rows["playbooks"] == [] and rows["collapsed"] == ["paul:a::real"]


def test_a_topic_without_the_expert_prefix_is_refused():
    mod = _load()
    a = _arts(scen={"rows": [_row("onboarding_kickoff")]}, lb={"pairs": []},
              pb={"documents": {}})
    with pytest.raises(mod.Refused, match="prefix"):
        mod.build_rows("paul", a)


def test_an_exchange_filed_under_a_foreign_topic_is_refused():
    mod = _load()
    with pytest.raises(mod.Refused, match="not one of"):
        mod.build_rows("paul", _arts(lb={"pairs": [_pair("c1.txt", 3, "naren_topic")]}))


def test_a_playbook_for_a_non_coachable_topic_is_refused():
    mod = _load()
    with pytest.raises(mod.Refused, match="not a coachable"):
        mod.build_rows("paul", _arts(pb={"documents": {"x": _doc("paul:sink")}}))


def test_duplicate_call_turn_is_refused():
    mod = _load()
    with pytest.raises(mod.Refused, match="same"):
        mod.build_rows("paul", _arts(lb={"pairs": [_pair("c1.txt", 3, "paul:a"),
                                                   _pair("c1.txt", 3, "paul:a")]}))


def test_production_is_refused(monkeypatch):
    mod = _load()
    monkeypatch.setenv("X_URL", "postgresql://u:p@coder-pets-tray-postgres.abc.rds.amazonaws.com/db")
    with pytest.raises(mod.Refused, match="production"):
        mod.target_url("X_URL")


def test_any_change_to_narens_rows_rolls_back():
    mod = _load()
    fp = {"pairs": 10, "pairs_sum": "a"}
    mod.check_fingerprint(fp, dict(fp))
    with pytest.raises(mod.Refused, match="ROLLED BACK"):
        mod.check_fingerprint(fp, {"pairs": 10, "pairs_sum": "b"})
