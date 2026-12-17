"""Where the service reads product docs from (ADR 0020, 2026-12-18).

Production's Brain is on RDS and holds the docs in brain.cortex_chunks; a laptop reads the
SQLite store ops/chunk_cortex.py builds. CORTEX_CHUNKS_DB names a SQLite file explicitly and
always wins; otherwise a Brain database that has the table is read, and one without it (Neon,
or RDS before migration 0004) falls back to the default SQLite file."""
from ops import serve_ask_naren as serve
from shared import cortex_search


class _Conn:
    def __init__(self, has_table: bool):
        self.has_table = has_table

    def execute(self, sql, params=None, **_kw):
        conn = self

        class _Cur:
            def fetchone(self):
                assert "to_regclass" in sql and "cortex_chunks" in sql
                return ("cortex_chunks" if conn.has_table else None,)
        return _Cur()


def _spy(monkeypatch):
    seen = []

    class _Index:
        def __len__(self):
            return 1
    monkeypatch.setattr(cortex_search.CortexIndex, "load",
                        classmethod(lambda cls, path=None: seen.append(("sqlite", str(path))) or _Index()))
    monkeypatch.setattr(cortex_search.CortexIndex, "load_postgres",
                        classmethod(lambda cls, conn: seen.append(("postgres", conn)) or _Index()))
    return seen


def test_a_brain_database_with_the_docs_table_is_read(monkeypatch):
    monkeypatch.delenv("CORTEX_CHUNKS_DB", raising=False)
    seen = _spy(monkeypatch)
    conn = _Conn(has_table=True)
    serve._load_docs(conn)
    assert seen == [("postgres", conn)]


def test_without_the_table_the_default_sqlite_store_is_read(monkeypatch):
    monkeypatch.delenv("CORTEX_CHUNKS_DB", raising=False)
    seen = _spy(monkeypatch)
    serve._load_docs(_Conn(has_table=False))
    assert seen == [("sqlite", str(cortex_search.DEFAULT_DB))]


def test_a_named_sqlite_file_always_wins(monkeypatch):
    monkeypatch.setenv("CORTEX_CHUNKS_DB", "/somewhere/chunks.db")
    seen = _spy(monkeypatch)
    serve._load_docs(_Conn(has_table=True))
    assert seen == [("sqlite", "/somewhere/chunks.db")]
