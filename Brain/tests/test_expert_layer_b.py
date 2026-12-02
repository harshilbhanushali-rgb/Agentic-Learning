"""ops/expert_layer_b.py: a new expert's topics and exchanges, as artifacts, routed only among
their own topics with keys that can never collide with Naren's."""
import importlib.util
import sys
from pathlib import Path

import pytest

BRAIN = Path(__file__).resolve().parent.parent


def _load():
    spec = importlib.util.spec_from_file_location("expert_layer_b", BRAIN / "ops" / "expert_layer_b.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["expert_layer_b"] = mod
    spec.loader.exec_module(mod)
    return mod


ROWS = [
    {"cluster_id": "c1", "kind": "scenario", "scenario_key": "chatbot_whatsapp",
     "business_description": "Client asks whether screening runs on WhatsApp",
     "keyphrases": ["whatsapp screening"], "calls": 7, "n_items": 40, "coverage": 0.11,
     "triage": "scenario_candidate", "reason": "real need", "bloom_level": "understand",
     "soft_skills": ["clarity"]},
    {"cluster_id": "c2", "kind": "mechanics", "scenario_key": "acknowledgment",
     "business_description": "Backchannel", "keyphrases": ["okay"], "calls": 50},
    {"cluster_id": "c3", "kind": "merged", "scenario_key": None, "merge_into": "chatbot_whatsapp"},
    {"cluster_id": "c4", "kind": "mechanics", "scenario_key": "acknowledgment",
     "business_description": "Thanks", "keyphrases": ["thanks"], "calls": 30},
]


def test_refuses_naren():
    with pytest.raises(SystemExit, match="naren"):
        _load().expert_or_refuse("naren")


def test_every_topic_key_carries_the_experts_prefix():
    smap = _load().prefixed_scenario_map("paul", ROWS)
    assert set(smap) == {"paul:chatbot_whatsapp", "paul:acknowledgment", "paul:acknowledgment_1"}
    for k, v in smap.items():
        assert v["scenario_key"] == k            # routing copies THIS onto each pair
    assert smap["paul:chatbot_whatsapp"]["is_coachable"] is True
    assert smap["paul:acknowledgment"]["is_coachable"] is False


def test_topic_rows_match_the_live_loaders_shape_with_the_prefix():
    rows = _load().scenario_rows("paul", ROWS)
    by = {r["scenario_key"]: r for r in rows}
    w = by["paul:chatbot_whatsapp"]
    assert w["expert"] == "paul"
    assert w["is_coachable"] and w["cluster_kind"] == "scenario"
    assert w["support_calls"] == 7 and w["support_clauses"] == 40
    assert w["primary_topic"] == "ungrouped"          # same sentinel as Naren's map
    assert "paul:acknowledgment_1" in by              # duplicate sink keys suffixed, kept


def test_the_parse_runs_as_the_expert(monkeypatch):
    monkeypatch.setenv("NAREN_SPEAKER_NAME", "Naren Shankar")
    _load().speak_as("paul")
    import os
    assert os.environ["NAREN_SPEAKER_NAME"] == "Paul Bacon"


def test_artifacts_are_named_per_expert():
    mod = _load()
    assert mod.out_paths("paul") == (mod.ARTIFACTS_DIR / "paul_scenarios.json",
                                     mod.ARTIFACTS_DIR / "paul_layer_b.json")


def test_expert_pairs_are_extracted_like_the_live_brain(monkeypatch):
    # The live Naren Brain (bridge-v3, prod since 2026-11-11) was extracted with backchannel
    # bridging ON. An expert extracted with it OFF would be a different extraction rule.
    monkeypatch.delenv("BRAIN_BRIDGE_BACKCHANNELS", raising=False)
    _load().speak_as("paul")
    import os
    assert os.environ["BRAIN_BRIDGE_BACKCHANNELS"] == "1"


def test_retired_topics_become_noise_and_say_so():
    mod = _load()
    smap = mod.prefixed_scenario_map("paul", ROWS, retire={"chatbot_whatsapp"})
    assert smap["paul:chatbot_whatsapp"]["is_coachable"] is False
    rows = {r["scenario_key"]: r for r in mod.scenario_rows("paul", ROWS, retire={"chatbot_whatsapp"})}
    assert rows["paul:chatbot_whatsapp"]["is_coachable"] is False
    assert rows["paul:chatbot_whatsapp"]["cluster_kind"] == "retired"
    assert rows["paul:acknowledgment"]["cluster_kind"] == "mechanics"     # others untouched


def test_retiring_an_unknown_topic_is_refused():
    with pytest.raises(SystemExit, match="not_a_topic"):
        _load().prefixed_scenario_map("paul", ROWS, retire={"not_a_topic"})
