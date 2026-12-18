"""shared/cortex_search.py: exact cosine ranking and the project filter, on hand-built vectors."""
import sqlite3

import numpy as np
import pytest

from shared.cortex_search import CortexIndex

COLS = ("chunk_key, project, slug_path, ordinal, title, url, section, breadcrumb, text, context, "
        "embedding, model, created_at")


def make_db(tmp_path, rows):
    db = tmp_path / "chunks.db"
    con = sqlite3.connect(db)
    con.execute(f"CREATE TABLE chunks ({COLS})")
    for i, (project, vec) in enumerate(rows):
        con.execute(f"INSERT INTO chunks ({COLS}) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", (
            f"k{i}", project, f"p{i}", 0, f"T{i}", f"u{i}", "", f"{project} > T{i}", f"text {i}",
            f"ctx {i}", np.asarray(vec, dtype=np.float32).tobytes(), "m", "now"))
    con.commit()
    con.close()
    return db


def test_ranks_by_cosine_and_respects_k(tmp_path):
    idx = CortexIndex.load(make_db(tmp_path, [("a", [1, 0, 0]), ("a", [0, 1, 0]), ("b", [0.9, 0.1, 0])]))
    hits = idx.search([1, 0, 0], k=2)
    assert [h.title for h in hits] == ["T0", "T2"]
    assert hits[0].score == pytest.approx(1.0)


def test_project_filter_excludes_other_products(tmp_path):
    idx = CortexIndex.load(make_db(tmp_path, [("a", [1, 0, 0]), ("b", [0.9, 0.1, 0])]))
    assert [h.project for h in idx.search([1, 0, 0], k=5, projects=["b"])] == ["b"]


def test_wrong_query_width_is_refused(tmp_path):
    idx = CortexIndex.load(make_db(tmp_path, [("a", [1, 0, 0])]))
    with pytest.raises(ValueError):
        idx.search([1, 0], k=1)


# -- the same index, read from brain.cortex_chunks in Postgres (production, 2026-12-18) ----------

import struct  # noqa: E402


def _pgvector_send(vec) -> bytes:
    """What `vector_send(embedding)` returns: pgvector's binary form, as the loader writes it
    (ops/load_cortex_pgvector.py `_vector`, without COPY's length prefix)."""
    v = np.asarray(vec, dtype=np.float32)
    return struct.pack("!hh", len(v), 0) + v.astype(">f4").tobytes()


class _PgConn:
    """A read-only connection holding brain.cortex_chunks rows, in the reader's column order."""

    def __init__(self, rows):
        self.rows, self.sql, self.binary = rows, [], None

    def execute(self, sql, params=None, binary=False):
        self.sql.append(sql)
        self.binary = binary
        rows = self.rows

        class _Cur:
            def fetchall(self):
                return rows
        return _Cur()


def _pg_row(project, vec, n, kind="content", updated="2026-12-01T00:00:00+00:00"):
    return (_pgvector_send(vec), project, f"T{n}", "", f"{project} > T{n}", f"ctx {n}",
            f"text {n}", f"u{n}", f"P{n}", kind, "section", updated)


def test_reads_the_postgres_store_into_the_same_exact_search():
    conn = _PgConn([_pg_row("a", [1, 0, 0], 0), _pg_row("a", [0, 1, 0], 1),
                    _pg_row("b", [0.9, 0.1, 0], 2, kind="release-notes")])
    idx = CortexIndex.load_postgres(conn)
    assert len(idx) == 3
    hits = idx.search([1, 0, 0], k=2)
    assert [h.title for h in hits] == ["T0", "T2"]
    assert hits[0].score == pytest.approx(1.0)
    assert hits[1].page_kind == "release-notes" and hits[1].product_name == "P2"
    assert hits[1].page_updated_at == "2026-12-01T00:00:00+00:00"
    assert conn.binary is True                      # vectors as raw bytes, not ~100 MB of text
    assert "cortex_chunks" in conn.sql[0] and "order by project, slug_path, ordinal" in conn.sql[0].lower()


def test_decodes_the_loaders_own_encoding_exactly():
    import importlib.util
    import pathlib
    import sys
    path = pathlib.Path(__file__).resolve().parents[1] / "ops" / "load_cortex_pgvector.py"
    spec = importlib.util.spec_from_file_location("load_cortex_pgvector_for_reader", path)
    loader = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = loader
    spec.loader.exec_module(loader)
    vec = np.random.default_rng(7).standard_normal(3072).astype(np.float32)
    sent = loader._vector(vec.tobytes())[4:]           # COPY's int32 length prefix off
    idx = CortexIndex.load_postgres(_PgConn([(sent, "a", "T", "", "a > T", "c", "t", "u",
                                              None, None, None, None)]))
    assert idx.search(vec, k=1)[0].score == pytest.approx(1.0, abs=1e-6)


def test_an_empty_postgres_store_is_a_startup_failure_not_docs_off():
    with pytest.raises(RuntimeError, match="no chunks"):
        CortexIndex.load_postgres(_PgConn([]))


def test_chunks_of_different_widths_are_refused():
    with pytest.raises(RuntimeError, match="width"):
        CortexIndex.load_postgres(_PgConn([_pg_row("a", [1, 0, 0], 0), _pg_row("a", [1, 0], 1)]))
