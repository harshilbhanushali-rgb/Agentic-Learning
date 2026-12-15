"""Search the contextual Cortex chunks built by ops/chunk_cortex.py.

The store is small (a few thousand chunks), so search is exact cosine over an in-memory float32
matrix -- no index, no approximation. A query is embedded with the same model the chunks were
(gemini-embedding-2 @ 3072, task type inert on this model), so docs and call exchanges share one
embedding space.

    index = CortexIndex.load()                       # Brain/cortex_kb/chunks.db by default
    hits = index.search(gateway.embed_one(query), k=5, projects=["ai-scheduling"])
"""
from __future__ import annotations

import pathlib
import sqlite3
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


class CortexIndex:
    def __init__(self, rows: list[tuple], matrix: np.ndarray):
        self._rows = rows
        self._matrix = matrix
        self._projects = np.array([r[0] for r in rows])

    @classmethod
    def load(cls, db_path: pathlib.Path | str = DEFAULT_DB) -> "CortexIndex":
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            got = con.execute(
                "SELECT project, title, section, breadcrumb, context, text, url, embedding "
                "FROM chunks ORDER BY project, slug_path, ordinal").fetchall()
        finally:
            con.close()
        if not got:
            raise RuntimeError(f"no chunks in {db_path}; run ops/chunk_cortex.py first")
        matrix = np.vstack([np.frombuffer(r[7], dtype=np.float32) for r in got])
        matrix /= np.linalg.norm(matrix, axis=1, keepdims=True)
        return cls([r[:7] for r in got], matrix)

    def __len__(self) -> int:
        return len(self._rows)

    def search(self, query_vec, k: int = 5, projects: list[str] | None = None) -> list[DocHit]:
        q = np.asarray(query_vec, dtype=np.float32)
        if q.shape[0] != self._matrix.shape[1]:
            raise ValueError(f"query has {q.shape[0]} dims, chunks have {self._matrix.shape[1]}")
        scores = self._matrix @ (q / np.linalg.norm(q))
        if projects:
            scores = np.where(np.isin(self._projects, projects), scores, -np.inf)
        order = np.argsort(-scores)[:k]
        return [DocHit(float(scores[i]), *self._rows[i]) for i in order if np.isfinite(scores[i])]
