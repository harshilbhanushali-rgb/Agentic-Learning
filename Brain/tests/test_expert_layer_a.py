"""ops/expert_layer_a.py: a new expert's topic map, built by the same chain as Naren's.

ops/ is not a package, so the driver is loaded by file path.
"""
import importlib.util
import json
import sys
from pathlib import Path

import pytest

BRAIN = Path(__file__).resolve().parent.parent


def _load():
    spec = importlib.util.spec_from_file_location("expert_layer_a", BRAIN / "ops" / "expert_layer_a.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["expert_layer_a"] = mod
    spec.loader.exec_module(mod)
    return mod


def test_refuses_naren():
    # Naren's map is the live one; this tool only ever builds a NEW expert's.
    with pytest.raises(SystemExit, match="naren"):
        _load().expert_or_refuse("naren")


def test_artifacts_are_named_per_expert():
    mod = _load()
    assert mod.clusters_path("paul").name == "paul_clusters.json"
    assert mod.arm_name("paul") == "paul_base36"


def test_adjudication_child_parses_as_the_expert():
    # adjudication_ab re-parses the corpus through config's NAREN_SPEAKER_NAME and refuses on
    # a pool mismatch, so the child process MUST see the expert's speaker name.
    mod = _load()
    env = mod.child_env("paul", base={"NAREN_SPEAKER_NAME": "Naren Shankar", "X": "1"})
    assert env["NAREN_SPEAKER_NAME"] == "Paul Bacon"
    assert env["X"] == "1"


def test_adjudication_command_matches_the_live_maps_recipe():
    mod = _load()
    cmd = mod.adjudication_args("paul")
    a = dict(zip(cmd[::2], cmd[1::2]))
    assert a["--clusters-from"].endswith("paul_clusters.json")
    assert a["--membership"] == "base"
    assert a["--chat-model"] == "gemini-3.6-flash"
    assert a["--reasoning-effort"] == "medium"
    assert a["--recordings"] == "recordings_experts/paul"
    assert a["--arm"] == "paul_base36"


def _transcript(d: Path, stem: str, lines: list[tuple[str, str]], roster: list[dict]):
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{stem}.txt").write_text("\n\n".join(f"{s}\n{t}" for s, t in lines) + "\n",
                                   encoding="utf-8")
    (d / f"{stem}.speakers.json").write_text(json.dumps({"meeting_uuid": stem, "speakers": roster}),
                                             encoding="utf-8")


def test_pool_collects_client_lines_and_never_the_experts(tmp_path, monkeypatch):
    mod = _load()
    roster = [{"id": 1, "name": "Paul Bacon", "email": "paul@joveo.com", "is_rep": True},
              {"id": 2, "name": "Dana Client", "email": "dana@acme.com", "is_rep": False}]
    corpus = tmp_path / "recordings_experts" / "paul"
    _transcript(corpus, "c1", [
        ("Dana Client", "We need the chatbot to screen nurses on WhatsApp before the interview."),
        ("Paul Bacon", "That is exactly what the AI interviewer does, over voice or video."),
        ("Dana Client", "How does it hand the shortlisted candidates back into our ATS today?"),
    ], roster)
    monkeypatch.chdir(tmp_path)
    texts, call_ids = mod.build_pool("paul")
    assert any("WhatsApp" in t for t in texts)
    assert not any("AI interviewer" in t for t in texts)      # the expert's own words
    assert set(call_ids) == {"c1"} or len(set(call_ids)) == 1
