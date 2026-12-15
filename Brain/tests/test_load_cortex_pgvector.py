"""ops/load_cortex_pgvector.py: the reconcile plan, its guards, and the binary COPY encoding.

No database: the plan is a pure function of two dicts, and the COPY stream is decoded here.
"""
import importlib.util
import sqlite3
import struct
import sys
from pathlib import Path

import numpy as np
import pytest

BRAIN = Path(__file__).resolve().parents[1]


def _load():
    spec = importlib.util.spec_from_file_location("load_cortex_pgvector",
                                                  BRAIN / "ops" / "load_cortex_pgvector.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod  # @dataclass looks its module up here
    spec.loader.exec_module(mod)
    return mod


L = _load()


def vec(seed: int) -> bytes:
    return np.random.default_rng(seed).standard_normal(L.WIDTH).astype(np.float32).tobytes()


def row(key: str, seed: int = 0, **over) -> dict:
    r = {"chunk_key": key, "project": "ai-scheduling", "slug_path": f"docs/{key}", "ordinal": 0,
         "title": "T", "url": "https://x", "section": "S", "breadcrumb": "P > T > S",
         "text": f"text {key}", "context": "topic", "model": "gemini-embedding-2",
         "created_at": "2026-12-14T21:35:30+00:00", "product_name": "AI Scheduling",
         "page_kind": "content", "node_type": "page", "chunk_type": "section",
         "feature_area": None, "node_id": "n1",
         "page_updated_at": "2026-11-23T16:16:38.068962+00:00", "page_content_hash": "h1",
         "embedding": vec(seed)}
    r.update(over)
    r["embedding_sha256"] = L.embedding_sha256(r["embedding"])
    return r


def target_of(*rows) -> dict:
    """What read_target returns: no embedding, no breadcrumb/text."""
    keep = ("chunk_key",) + L.COMPARED + ("embedding_sha256",)
    return {r["chunk_key"]: {c: r[c] for c in keep} for r in rows}


# ---------------------------------------------------------------------------------------
# the plan
# ---------------------------------------------------------------------------------------

def test_new_key_is_inserted_and_gone_key_deleted():
    plan = L.plan_reconcile({"a": row("a"), "b": row("b")}, target_of(row("b"), row("z")))
    assert plan.insert == ("a",)
    assert plan.delete == ("z",)
    assert plan.replace == () and plan.update == ()
    assert plan.unchanged == 1


def test_identical_rows_need_no_write():
    src = {k: row(k, i) for i, k in enumerate("abc")}
    plan = L.plan_reconcile(src, target_of(*src.values()))
    assert plan.writes == 0 and plan.unchanged == 3


@pytest.mark.parametrize("column,value", [("ordinal", 7), ("title", "Renamed"),
                                          ("page_updated_at", "2026-12-01T00:00:00+00:00"),
                                          ("feature_area", "goals"), ("context", "new topic")])
def test_changed_metadata_with_same_embedding_is_an_update(column, value):
    plan = L.plan_reconcile({"a": row("a", **{column: value})}, target_of(row("a")))
    assert plan.update == ("a",)
    assert plan.replace == () and plan.insert == () and plan.delete == ()


def test_changed_embedding_replaces_the_row_and_is_not_also_an_update():
    plan = L.plan_reconcile({"a": row("a", seed=1, title="New")}, target_of(row("a", seed=0)))
    assert plan.replace == ("a",)
    assert plan.update == ()


def test_breadcrumb_and_text_are_not_compared():
    """They are inside the key's hash; reading them back would cost ~10 MB a day for nothing."""
    assert "breadcrumb" not in L.COMPARED and "text" not in L.COMPARED
    assert "chunk_key" not in L.COMPARED


def test_metadata_update_never_writes_the_embedding():
    sql = L.update_sql()
    assert "embedding" not in sql
    assert sql.count("%s") == len(L.COMPARED) + 1


def test_plan_is_sorted_so_runs_are_reproducible():
    src = {k: row(k) for k in ["c", "a", "b"]}
    assert L.plan_reconcile(src, {}).insert == ("a", "b", "c")


# ---------------------------------------------------------------------------------------
# guards
# ---------------------------------------------------------------------------------------

def test_empty_source_is_refused():
    plan = L.plan_reconcile({}, target_of(row("a")))
    with pytest.raises(L.Refused, match="no chunks"):
        L.check_plan(plan, source_rows=0, target_rows=1)


def test_deleting_more_than_half_is_refused_unless_allowed():
    tgt = target_of(*(row(str(i)) for i in range(10)))
    src = {k: row(k) for k in ["0", "1", "2", "3"]}  # 6 of 10 would go
    plan = L.plan_reconcile(src, tgt)
    with pytest.raises(L.Refused, match="--allow-large-delete"):
        L.check_plan(plan, source_rows=len(src), target_rows=len(tgt))
    L.check_plan(plan, source_rows=len(src), target_rows=len(tgt), allow_large_delete=True)


def test_deleting_half_or_less_and_a_first_load_pass():
    tgt = target_of(*(row(str(i)) for i in range(10)))
    src = {str(i): row(str(i)) for i in range(5)}
    L.check_plan(L.plan_reconcile(src, tgt), source_rows=5, target_rows=10)
    L.check_plan(L.plan_reconcile(src, {}), source_rows=5, target_rows=0)


def test_wrong_width_is_refused():
    with pytest.raises(L.Refused, match="bytes"):
        L.validate_source({"a": row("a", embedding=np.zeros(1024, np.float32).tobytes())})


def test_nan_is_refused():
    bad = np.zeros(L.WIDTH, np.float32)
    bad[5] = np.nan
    with pytest.raises(L.Refused, match="NaN"):
        L.validate_source({"a": row("a", embedding=bad.tobytes())})


def test_mixed_models_are_refused():
    with pytest.raises(L.Refused, match="mixes"):
        L.validate_source({"a": row("a"), "b": row("b", model="other-model")})


# ---------------------------------------------------------------------------------------
# reading SQLite
# ---------------------------------------------------------------------------------------

def test_read_source_hashes_each_embedding(tmp_path):
    db = tmp_path / "chunks.db"
    con = sqlite3.connect(db)
    cols = L.ROW_COLUMNS + ("embedding",)
    con.execute(f"CREATE TABLE chunks ({', '.join(cols)})")
    r = row("a", seed=3)
    con.execute(f"INSERT INTO chunks VALUES ({', '.join('?' * len(cols))})", [r[c] for c in cols])
    con.commit()
    con.close()
    got = L.read_source(db)
    assert set(got) == {"a"}
    assert got["a"]["embedding_sha256"] == r["embedding_sha256"]
    assert got["a"]["embedding"] == r["embedding"]


def test_missing_store_is_refused(tmp_path):
    with pytest.raises(L.Refused, match="no SQLite store"):
        L.read_source(tmp_path / "nope.db")


# ---------------------------------------------------------------------------------------
# the binary COPY stream
# ---------------------------------------------------------------------------------------

def decode(stream: bytes) -> list[list]:
    """A minimal reader of Postgres binary COPY, typed by INSERT_COLUMNS."""
    assert stream.startswith(b"PGCOPY\n\xff\r\n\x00")
    pos = 11 + 8
    rows = []
    while True:
        (n,) = struct.unpack_from("!h", stream, pos)
        pos += 2
        if n == -1:
            assert pos == len(stream)
            return rows
        assert n == len(L.INSERT_COLUMNS)
        out = []
        for col in L.INSERT_COLUMNS:
            (size,) = struct.unpack_from("!i", stream, pos)
            pos += 4
            if size == -1:
                out.append(None)
                continue
            data = stream[pos:pos + size]
            pos += size
            if col == "ordinal":
                out.append(struct.unpack("!i", data)[0])
            elif col == "embedding":
                dims, unused = struct.unpack_from("!hh", data)
                assert unused == 0 and size == 4 + 4 * dims
                out.append(np.frombuffer(data[4:], dtype=">f4").astype(np.float32))
            else:
                out.append(data.decode("utf-8"))
        rows.append(out)


def test_copy_payload_round_trips_every_column():
    rows = [row("a", seed=1, ordinal=3, feature_area=None), row("b", seed=2, title="Ünïcode ✓")]
    decoded = decode(b"".join(L.copy_payload(rows)))
    assert len(decoded) == 2
    for src, got in zip(rows, decoded):
        fields = dict(zip(L.INSERT_COLUMNS, got))
        for c in L.INSERT_COLUMNS:
            if c == "embedding":
                assert np.array_equal(fields[c], np.frombuffer(src[c], dtype=np.float32))
                assert len(fields[c]) == L.WIDTH
            else:
                assert fields[c] == src[c], c
    assert dict(zip(L.INSERT_COLUMNS, decoded[0]))["feature_area"] is None


def test_copy_payload_of_nothing_is_header_and_trailer():
    assert decode(b"".join(L.copy_payload([]))) == []
