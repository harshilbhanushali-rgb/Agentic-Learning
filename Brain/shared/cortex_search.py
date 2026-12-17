"""Search the contextual Cortex chunks built by ops/chunk_cortex.py.

The store is small (a few thousand chunks), so search is exact cosine over an in-memory float32
matrix -- no index, no approximation. A query is embedded with the same model the chunks were
(gemini-embedding-2 @ 3072, task type inert on this model), so docs and call exchanges share one
embedding space.

    index = CortexIndex.load()                       # Brain/cortex_kb/chunks.db by default
    index = CortexIndex.load_postgres(conn)          # brain.cortex_chunks (production)
    hits = index.search(gateway.embed_one(query), k=5, projects=["ai-scheduling"])

Each hit also carries the page's product name, kind (content | release-notes | faq | support |
api), chunk type and last-updated time, when the store has those columns (a store built before
they existed still loads; they come back None).
"""
from __future__ import annotations

import pathlib
import sqlite3
from collections import Counter
from dataclasses import dataclass

import numpy as np

DEFAULT_DB = pathlib.Path(__file__).resolve().parents[1] / "cortex_kb" / "chunks.db"


def _from_vector_send(blob: bytes) -> np.ndarray:
    """pgvector's binary form back to float32: int16 dims, int16 unused, big-endian float4s."""
    dims = int.from_bytes(blob[:2], "big", signed=True)
    vec = np.frombuffer(blob, dtype=">f4", offset=4)
    if len(vec) != dims:
        raise RuntimeError(f"a stored vector says {dims} dims but holds {len(vec)}")
    return vec.astype(np.float32)


@dataclass(frozen=True)
class DocHit:
    score: float
    project: str
    title: str
    section: str
    breadcrumb: str
    context: str
    text: str
    url: str
    product_name: str | None = None
    page_kind: str | None = None
    chunk_type: str | None = None
    page_updated_at: str | None = None


# Columns added to the store after its first version; selected only when present.
_META = ("product_name", "page_kind", "chunk_type", "page_updated_at")


class CortexIndex:
    def __init__(self, rows: list[tuple], matrix: np.ndarray):
        self._rows = rows
        self._matrix = matrix
        self._projects = np.array([r[0] for r in rows])
        self._kinds = np.array([r[8] or "" for r in rows])

    @classmethod
    def load(cls, db_path: pathlib.Path | str = DEFAULT_DB) -> "CortexIndex":
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            have = {r[1] for r in con.execute("PRAGMA table_info(chunks)")}
            meta = ", ".join(c if c in have else f"NULL AS {c}" for c in _META)
            got = con.execute(
                f"SELECT embedding, project, title, section, breadcrumb, context, text, url, {meta} "
                "FROM chunks ORDER BY project, slug_path, ordinal").fetchall()
        finally:
            con.close()
        if not got:
            raise RuntimeError(f"no chunks in {db_path}; run ops/chunk_cortex.py first")
        return cls._built([np.frombuffer(r[0], dtype=np.float32) for r in got],
                          [r[1:] for r in got], str(db_path))

    @classmethod
    def load_postgres(cls, conn) -> "CortexIndex":
        """The same index from brain.cortex_chunks (migration 0004), which
        ops/load_cortex_pgvector.py keeps in step with the SQLite store. Read ONCE, on the
        service's read-only startup connection, and searched in memory exactly as the SQLite
        store is: a few thousand chunks need no per-question database call.

        The table is found through the search path (`brain, extensions` on RDS), as every other
        Brain table is. Vectors come back as `vector_send`'s raw bytes -- int16 dims, int16
        unused, then big-endian float4s -- over a binary cursor, so ~50 MB of floats is not
        sent as ~100 MB of hex or text."""
        got = conn.execute(
            "select vector_send(embedding), project, title, section, breadcrumb, context, text, "
            f"url, {', '.join(_META)} from cortex_chunks order by project, slug_path, ordinal",
            binary=True).fetchall()
        if not got:
            raise RuntimeError("no chunks in brain.cortex_chunks; run ops/load_cortex_pgvector.py "
                               "first")
        return cls._built([_from_vector_send(bytes(r[0])) for r in got],
                          [tuple(r[1:]) for r in got], "brain.cortex_chunks")

    @classmethod
    def _built(cls, vectors: list[np.ndarray], rows: list[tuple], source: str) -> "CortexIndex":
        widths = {len(v) for v in vectors}
        if len(widths) != 1:
            raise RuntimeError(f"chunks in {source} have more than one width: {sorted(widths)}")
        matrix = np.vstack(vectors)                  # float32 already: no second 50 MB copy
        matrix /= np.linalg.norm(matrix, axis=1, keepdims=True)
        return cls(rows, matrix)

    def __len__(self) -> int:
        return len(self._rows)

    def products(self) -> Counter:
        """Chunk counts by (project, product_name, page_kind)."""
        return Counter((r[0], r[7], r[8]) for r in self._rows)

    def search(self, query_vec, k: int = 5, projects: list[str] | None = None,
               kinds: list[str] | None = None) -> list[DocHit]:
        q = np.asarray(query_vec, dtype=np.float32)
        if q.shape[0] != self._matrix.shape[1]:
            raise ValueError(f"query has {q.shape[0]} dims, chunks have {self._matrix.shape[1]}")
        scores = self._matrix @ (q / np.linalg.norm(q))
        if projects:
            scores = np.where(np.isin(self._projects, projects), scores, -np.inf)
        if kinds:
            scores = np.where(np.isin(self._kinds, kinds), scores, -np.inf)
        order = np.argsort(-scores)[:k]
        return [DocHit(float(scores[i]), *self._rows[i]) for i in order if np.isfinite(scores[i])]
