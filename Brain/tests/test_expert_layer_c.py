"""ops/expert_layer_c.py: a new expert's playbooks through the unchanged Layer C machinery, with
only its three inputs swapped (exchanges, accounts, topic descriptions) and no database."""
import importlib.util
import json
import sys
from pathlib import Path

import pytest

BRAIN = Path(__file__).resolve().parent.parent


def _load():
    spec = importlib.util.spec_from_file_location("expert_layer_c", BRAIN / "ops" / "expert_layer_c.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["expert_layer_c"] = mod
    spec.loader.exec_module(mod)
    return mod


SCEN = {"rows": [
    {"scenario_key": "paul:a", "business_description": "A", "keyphrases": ["a"],
     "is_coachable": True, "cluster_kind": "scenario"},
    {"scenario_key": "paul:retired", "business_description": "R", "keyphrases": ["r"],
     "is_coachable": False, "cluster_kind": "retired"},
    {"scenario_key": "paul:ack", "business_description": "ok", "keyphrases": ["ok"],
     "is_coachable": False, "cluster_kind": "mechanics"},
]}
PAIRS = {"pairs": [
    {"call_filename": "c1.txt", "turn_index": 3, "trigger_text": "t", "response_text": "r",
     "scenario_key": "paul:a"},
    {"call_filename": "c1.txt", "turn_index": 9, "trigger_text": "t2", "response_text": "r2",
     "scenario_key": "paul:retired"},
    {"call_filename": "c2.txt", "turn_index": 1, "trigger_text": "t3", "response_text": "r3",
     "scenario_key": "paul:ack"},
]}


def test_refuses_naren():
    with pytest.raises(SystemExit, match="naren"):
        _load().expert_or_refuse("naren")


def test_playbooks_are_attempted_for_every_coachable_topic_and_no_other(tmp_path):
    mod = _load()
    sub = mod.substrate_from_artifacts(SCEN, PAIRS)
    assert set(sub["by_key"]) == {"paul:a"}                # retired and sinks never get one
    assert [p["turn_index"] for p in sub["by_key"]["paul:a"]] == [3]
    assert mod.coachable_keys(SCEN) == ["paul:a"]


def test_topic_descriptions_come_from_the_artifact_not_a_database():
    smap = _load().scenario_map_from_artifact(SCEN)
    assert smap["paul:a"] == {"scenario_key": "paul:a", "business_description": "A",
                              "keyphrases": ["a"], "is_coachable": True,
                              "cluster_kind": "scenario"}


def test_the_process_cannot_reach_a_database(monkeypatch):
    mod = _load()
    import psycopg
    monkeypatch.setattr(psycopg, "connect", psycopg.connect)   # restored after the test
    mod.forbid_database()
    with pytest.raises(SystemExit, match="database"):
        psycopg.connect("postgresql://x")


def test_artifacts_carry_the_expert_tag():
    assert _load().tag_for("paul") == "paul"


def test_shards_split_every_topic_exactly_once():
    mod = _load()
    keys = [f"paul:t{i}" for i in range(11)]
    parts = [mod.shard_keys(keys, i, 5) for i in range(1, 6)]
    assert sorted(k for p in parts for k in p) == sorted(keys)
    assert all(parts) and len({k for p in parts for k in p}) == len(keys)
    assert mod.tag_for("paul", (2, 5)) == "paul_s2of5"


def test_bad_shard_is_refused():
    with pytest.raises(SystemExit, match="shard"):
        _load().parse_shard("6/5")


def test_personal_key_is_loaded_from_its_own_file_into_this_process(tmp_path, monkeypatch):
    mod = _load()
    f = tmp_path / ".env.personal"
    f.write_text("LLM_GATEWAY_KEY=sk-test-personal\n", encoding="utf-8")
    monkeypatch.setenv("LLM_GATEWAY_KEY", "sk-shared")
    mod.use_personal_key(f)
    import os
    assert os.environ["LLM_GATEWAY_KEY"] == "sk-test-personal"


def test_missing_personal_key_is_refused(tmp_path):
    with pytest.raises(SystemExit, match="personal"):
        _load().use_personal_key(tmp_path / "nope")


def test_merge_joins_the_shards_and_refuses_to_overwrite(tmp_path, monkeypatch):
    mod = _load()
    monkeypatch.setattr(mod, "ARTIFACTS_DIR", tmp_path)
    for i, scen in ((1, "paul:a"), (2, "paul:b")):
        t = f"paul_s{i}of2"
        (tmp_path / f"pbf_{t}_evidence.json").write_text(json.dumps(
            {"identity": {"seed": 1}, "per_scenario": {scen: {"selected": []}}}))
        (tmp_path / f"pbf_{t}_playbooks.json").write_text(json.dumps(
            {"identity": {}, "calls_used": 3, "documents": {scen: {"playbook": {}}}}))
        (tmp_path / f"pbf_{t}_snapped.json").write_text(json.dumps(
            {"identity": {}, "documents": {f"{scen}::real": {"playbook": {}}}}))
    with pytest.raises(SystemExit, match="cover"):
        mod.merge_shards("paul", 2, expected=["paul:a", "paul:b", "paul:c"])
    assert not (tmp_path / "pbf_paul_snapped.json").exists()   # refused before writing
    mod.merge_shards("paul", 2, expected=["paul:a", "paul:b"])
    snap =json.loads((tmp_path / "pbf_paul_snapped.json").read_text())
    assert set(snap["documents"]) == {"paul:a::real", "paul:b::real"}
    pb = json.loads((tmp_path / "pbf_paul_playbooks.json").read_text())
    assert pb["calls_used"] == 6
    ev = json.loads((tmp_path / "pbf_paul_evidence.json").read_text())
    assert set(ev["per_scenario"]) == {"paul:a", "paul:b"}
    with pytest.raises(SystemExit, match="exists"):
        mod.merge_shards("paul", 2)


def test_merge_refuses_shards_built_from_different_inputs(tmp_path, monkeypatch):
    mod = _load()
    monkeypatch.setattr(mod, "ARTIFACTS_DIR", tmp_path)
    for i, (scen, sha) in enumerate((("paul:a", "old"), ("paul:b", "new")), start=1):
        t = f"paul_s{i}of2"
        (tmp_path / f"pbf_{t}_evidence.json").write_text(json.dumps(
            {"identity": {"corpus_sha": sha, "taxonomy_sha": "x"}, "per_scenario": {scen: {}}}))
        (tmp_path / f"pbf_{t}_playbooks.json").write_text(json.dumps(
            {"identity": {}, "calls_used": 1, "documents": {scen: {}}}))
        (tmp_path / f"pbf_{t}_snapped.json").write_text(json.dumps(
            {"identity": {}, "documents": {f"{scen}::real": {}}}))
    with pytest.raises(SystemExit, match="different inputs"):
        mod.merge_shards("paul", 2)
    assert not (tmp_path / "pbf_paul_snapped.json").exists()
