"""The Brain MCP's product-docs tools (search_docs, list_doc_products) on a tiny hand-built
store and a fake embedder: no gateway call, no database."""
import sqlite3

import numpy as np
import pytest

from brain_mcp import server
from brain_mcp.store import NotAllowed

COLS = ("chunk_key, project, slug_path, ordinal, title, url, section, breadcrumb, text, context, "
        "embedding, model, created_at, product_name, page_kind, chunk_type, page_updated_at")

# (project, product_name, page_kind, chunk_type, vector, text)
ROWS = [
    ("ai-scheduling", "AI Scheduling", "content", "section", [1, 0, 0],
     "Candidates pick a slot from the recruiter's calendar."),
    ("ai-scheduling", "AI Scheduling", "release-notes", "section", [0.9, 0.1, 0],
     "Launched: reschedule by SMS."),
    ("ai-chatbot", "AI Chatbot", "faq", "faq_question", [0.8, 0.2, 0],
     "Q: Does the chatbot speak Spanish? A: Yes."),
    ("tandem", "Tandem", "content", "section", [0, 0, 1], "Tandem pairs a recruiter with an agent."),
]


def make_db(path, rows=ROWS):
    con = sqlite3.connect(path)
    con.execute(f"CREATE TABLE chunks ({COLS})")
    for i, (project, name, kind, ctype, vec, text) in enumerate(rows):
        con.execute(f"INSERT INTO chunks ({COLS}) VALUES ({','.join('?' * 17)})", (
            f"k{i}", project, f"p{i}", 0, f"Page {i}", f"https://docs.example/{project}/p{i}",
            f"Section {i}", f"{name} > Page {i}", text, f"ctx {i}",
            np.asarray(vec, dtype=np.float32).tobytes(), "m", "now", name, kind, ctype,
            "2026-12-08T06:12:09+00:00"))
    con.commit()
    con.close()
    return path


@pytest.fixture
def store(tmp_path, monkeypatch):
    db = make_db(tmp_path / "chunks.db")
    monkeypatch.setenv("CORTEX_CHUNKS_DB", str(db))
    monkeypatch.setattr(server, "_docs", None)
    calls = []

    def fake_embed(text):
        calls.append(text)
        return [1.0, 0.0, 0.0]

    monkeypatch.setattr(server, "embed", fake_embed)
    return calls


def test_search_ranks_by_meaning_and_returns_citable_hits(store):
    hits = server.search_docs("how do candidates book a slot", limit=2)
    assert store == ["how do candidates book a slot"]  # one embedding per search
    assert [h["title"] for h in hits] == ["Page 0", "Page 1"]
    top = hits[0]
    assert top["product"] == "AI Scheduling" and top["project"] == "ai-scheduling"
    assert top["url"] == "https://docs.example/ai-scheduling/p0"
    assert top["section"] == "Section 0" and top["chunk_type"] == "section"
    assert top["page_kind"] == "content" and top["similarity"] == pytest.approx(1.0)
    assert "release_notes" not in top and "page_updated_at" not in top


def test_release_notes_are_flagged_with_their_date(store):
    [hit] = server.search_docs("sms", kind="release-notes")
    assert hit["release_notes"] is True
    assert hit["page_updated_at"] == "2026-12-08T06:12:09+00:00"


def test_product_filter_takes_slug_or_name(store):
    by_slug = server.search_docs("q", product="ai-chatbot")
    assert [h["project"] for h in by_slug] == ["ai-chatbot"]
    assert server.search_docs("q", product=" ai chatbot ") == by_slug


def test_unknown_product_or_kind_is_an_error_not_an_empty_list(store):
    with pytest.raises(NotAllowed, match="list_doc_products"):
        server.search_docs("q", product="ai-teleport")
    with pytest.raises(NotAllowed, match="kind must be"):
        server.search_docs("q", kind="blog")


def test_docs_text_is_not_masked(store, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("product docs must not go through client-name masking")
    monkeypatch.setattr(server, "mask", boom)
    hits = server.search_docs("q", product="tandem")
    assert hits[0]["text"] == "Tandem pairs a recruiter with an agent."


def test_list_doc_products_counts_chunks(store):
    products = {p["project"]: p for p in server.list_doc_products()}
    assert products["ai-scheduling"]["chunks"] == 2
    assert products["ai-scheduling"]["by_kind"] == {"content": 1, "release-notes": 1}
    assert products["tandem"]["product"] == "Tandem"


def test_store_is_loaded_once(store, monkeypatch):
    server.search_docs("q")
    loaded = server._docs
    server.search_docs("q")
    assert server._docs is loaded


def test_missing_store_says_how_to_build_it(tmp_path, monkeypatch):
    monkeypatch.setenv("CORTEX_CHUNKS_DB", str(tmp_path / "nope.db"))
    monkeypatch.setattr(server, "_docs", None)
    monkeypatch.setattr(server, "embed", lambda t: pytest.fail("no embedding without a store"))
    with pytest.raises(NotAllowed, match="ops/chunk_cortex.py"):
        server.search_docs("q")


def test_empty_store_says_how_to_build_it(tmp_path, monkeypatch):
    monkeypatch.setenv("CORTEX_CHUNKS_DB", str(make_db(tmp_path / "empty.db", rows=[])))
    monkeypatch.setattr(server, "_docs", None)
    with pytest.raises(NotAllowed, match="ops/chunk_cortex.py"):
        server.list_doc_products()
