"""ops/fetch_naren_4yr.py --expert: where an expert's pull lands, and where it never may.

ops/ is not a package (Brain/CLAUDE.md), so the script is loaded by file path, the way it
loads the fetcher itself.
"""
import importlib.util
import sys
from pathlib import Path

import pytest

BRAIN = Path(__file__).resolve().parent.parent


def _load():
    spec = importlib.util.spec_from_file_location("fetch_naren_4yr", BRAIN / "ops" / "fetch_naren_4yr.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["fetch_naren_4yr"] = mod
    spec.loader.exec_module(mod)
    return mod


def test_naren_default_is_unchanged():
    mod = _load()
    out_dir, attendee = mod.resolve_target("naren")
    assert out_dir == BRAIN / "recordings_pull_4yr"
    assert attendee == "naren@joveo.com"


def test_prateek_lands_in_his_own_pull_folder():
    mod = _load()
    out_dir, attendee = mod.resolve_target("prateek")
    assert out_dir == BRAIN / "recordings_experts" / "prateek_pull"
    assert attendee == "prateek@joveo.com"


def test_a_pull_never_writes_into_a_curated_corpus(monkeypatch):
    mod = _load()
    from shared import experts
    naren = experts.get("naren")
    rogue = experts.Expert(key="rogue", name="R", speaker_name="R", email="r@joveo.com",
                           corpus_dirs=("recordings_experts/rogue",), pull_dir="recordings",
                           scenario_prefix="rogue:")
    monkeypatch.setattr(experts, "get", lambda k: rogue if k == "rogue" else naren)
    monkeypatch.setattr(experts, "all_experts", lambda: [naren, rogue])
    with pytest.raises(SystemExit, match="curated"):
        mod.resolve_target("rogue")


def test_a_call_counts_as_fetched_only_with_both_files(tmp_path):
    mod = _load()
    (tmp_path / "s.txt").write_text("x", encoding="utf-8")
    assert not mod.already_fetched(tmp_path, "s")        # crash left no roster: re-fetch
    (tmp_path / "s.speakers.json").write_text("{}", encoding="utf-8")
    assert mod.already_fetched(tmp_path, "s")
