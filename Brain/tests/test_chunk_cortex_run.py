"""ops/chunk_cortex.py run behaviour the daily job depends on (no gateway, no real store).

1. A busy lock is a failure exit, so cortex_daily.sh stops instead of loading a store another run
   is still building into production.
2. Chunks no page produces any more are removed only after every replacement is stored, and kept
   when any replacement failed -- a changed page is never left with neither version.
"""
import fcntl
import os
import pathlib
import sqlite3
import sys

import numpy as np
import pytest

OPS = pathlib.Path(__file__).resolve().parents[1] / "ops"


@pytest.fixture
def cc(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(OPS))  # ops/ is deliberately not a package
    import chunk_cortex
    import shared.gateway as gateway
    monkeypatch.setattr(chunk_cortex, "KB", tmp_path)
    monkeypatch.setattr(chunk_cortex, "DB", tmp_path / "chunks.db")
    monkeypatch.setattr(gateway, "GatewayClient", lambda *a, **k: object())
    monkeypatch.setattr(sys, "argv", ["chunk_cortex.py"])
    return chunk_cortex


def page(slug: str, body: str) -> dict:
    return {"project": "p", "slugPath": slug, "title": slug, "nodeType": "page",
            "sectionType": "content", "body": body}


def want_for(cc, *pages):
    out = {}
    for pg in pages:
        for c in cc.page_chunks(pg, "P"):
            out[c.key] = (c, pg)
    return out


def keys(db) -> set:
    return {k for (k,) in sqlite3.connect(db).execute("SELECT chunk_key FROM chunks")}


def run(cc, monkeypatch, want, fail=False):
    monkeypatch.setattr(cc, "desired_chunks", lambda: (want, {"p": "P"}))

    def make_one(gw, c, page, product):
        if fail:
            raise RuntimeError("gateway down")
        return "topic", np.ones(4, dtype=np.float32)

    monkeypatch.setattr(cc, "make_one", make_one)
    cc.main()


BODY_V1 = "## A\n" + " ".join(["old"] * 120)
BODY_V2 = "## A\n" + " ".join(["new"] * 120)


def test_busy_lock_is_a_failure_exit(cc, tmp_path):
    holder = open(tmp_path / ".chunk.lock", "w")
    fcntl.flock(holder, fcntl.LOCK_EX | fcntl.LOCK_NB)
    with pytest.raises(SystemExit) as e:
        cc.main()
    assert e.value.code == cc.LOCK_BUSY_EXIT != 0


def test_old_chunks_removed_only_after_replacement_is_stored(cc, monkeypatch, tmp_path):
    v1 = want_for(cc, page("x", BODY_V1))
    run(cc, monkeypatch, v1)
    v2 = want_for(cc, page("x", BODY_V2))
    run(cc, monkeypatch, v2)
    assert keys(tmp_path / "chunks.db") == set(v2)


def test_failed_replacement_keeps_the_old_chunks(cc, monkeypatch, tmp_path):
    v1 = want_for(cc, page("x", BODY_V1))
    run(cc, monkeypatch, v1)
    v2 = want_for(cc, page("x", BODY_V2))
    with pytest.raises(SystemExit) as e:
        run(cc, monkeypatch, v2, fail=True)
    assert e.value.code == 1
    assert keys(tmp_path / "chunks.db") == set(v1)  # the page still has its previous version
