"""Search the contextual Cortex chunks built by ops/chunk_cortex.py.

The store is small (a few thousand chunks), so search is exact cosine over an in-memory float32
matrix -- no index, no approximation. A query is embedded with the same model the chunks were
(gemini-embedding-2 @ 3072, task type inert on this model), so docs and call exchanges share one
embedding space.

    index = CortexIndex.load()                       # Brain/cortex_kb/chunks.db by default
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
        matrix = np.vstack([np.frombuffer(r[0], dtype=np.float32) for r in got])
        matrix /= np.linalg.norm(matrix, axis=1, keepdims=True)
        return cls([r[1:] for r in got], matrix)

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
