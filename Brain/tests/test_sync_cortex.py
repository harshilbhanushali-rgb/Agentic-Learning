"""ops/sync_cortex.py: a checkpoint without its pages.json must not be treated as a delta base."""
import json
import os
import pathlib
import sys

import pytest

OPS = pathlib.Path(__file__).resolve().parents[1] / "ops"


@pytest.fixture
def sc(monkeypatch, tmp_path):
    os.environ.setdefault("CORTEX_KB_BASE", "http://invalid.example")
    os.environ.setdefault("CORTEX_KB_TOKEN", "fake")
    monkeypatch.syspath_prepend(str(OPS))  # ops/ is deliberately not a package
    import sync_cortex
    monkeypatch.setattr(sync_cortex, "OUT", tmp_path)
    monkeypatch.setattr(sync_cortex, "PAGES", tmp_path / "pages.json")
    monkeypatch.setattr(sync_cortex, "STATE", tmp_path / "state.json")
    monkeypatch.setattr(sync_cortex, "get", lambda path, **p: {"projects": []})
    monkeypatch.setattr(sys, "argv", ["sync_cortex.py"])
    return sync_cortex


def test_missing_pages_json_forces_a_full_sync(sc, tmp_path, monkeypatch):
    (tmp_path / "state.json").write_text(json.dumps({"checkpoint": "c_old"}))
    calls = []

    def export(since):
        calls.append(since)
        return ([{"project": "p", "slugPath": "a", "contentHash": "h", "body": "b"}], [], [], "c_new")

    monkeypatch.setattr(sc, "export", export)
    sc.main()
    assert calls == [None]  # a full export, not a delta from c_old
    assert json.loads((tmp_path / "state.json").read_text())["checkpoint"] == "c_new"


def test_delta_applies_onto_the_existing_mirror(sc, tmp_path, monkeypatch):
    (tmp_path / "state.json").write_text(json.dumps({"checkpoint": "c_old"}))
    (tmp_path / "pages.json").write_text(json.dumps({"p/a": {"project": "p", "slugPath": "a"}}))
    monkeypatch.setattr(sc, "export", lambda since: (
        [{"project": "p", "slugPath": "b", "contentHash": "h"}], [], [], "c_new"))
    sc.main()
    assert set(json.loads((tmp_path / "pages.json").read_text())) == {"p/a", "p/b"}
