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
