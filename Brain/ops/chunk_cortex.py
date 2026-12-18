"""Turn the local Cortex mirror into searchable, contextual chunks -- incrementally.

Reads Brain/cortex_kb/pages.json (from ops/sync_cortex.py), splits every page with
shared/cortex_chunks.py, and reconciles against Brain/cortex_kb/chunks.db:

  - a chunk whose key (hash of breadcrumb + text) is already stored is KEPT: no model call; its
    metadata (position, title, page dates, hashes...) is refreshed, which is free;
  - a chunk with a new key gets one context sentence from the chat model (contextual retrieval:
    the model sees the whole page and says where this piece sits in it) and one embedding of
    breadcrumb + context + text, in the Brain's own embedding space (gemini-embedding-2 @ 3072);
  - a stored chunk no page produces any more is DELETED.

Each new chunk is committed as soon as it is done, so an interrupted run resumes where it stopped.
Work runs on 2 threads: the gateway's in-flight budget is shared with production Ask Naren.

    .venv/bin/python Brain/ops/chunk_cortex.py --dry-run   # counts only, zero spend
    .venv/bin/python Brain/ops/chunk_cortex.py
"""
from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import json
import pathlib
import re
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed

import numpy as np
from dotenv import load_dotenv

BRAIN = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BRAIN))
load_dotenv(BRAIN / ".env")

from shared.cortex_chunks import Chunk, embedding_text, feature_area, page_chunks  # noqa: E402

KB = BRAIN / "cortex_kb"
DB = KB / "chunks.db"
WORKERS = 2
LOCK_BUSY_EXIT = 75  # EX_TEMPFAIL: another run holds the store; callers must not proceed
PAGE_WORDS_FOR_CONTEXT = 5000

SCHEMA = """
CREATE TABLE IF NOT EXISTS chunks (
    chunk_key   TEXT PRIMARY KEY,
    project     TEXT NOT NULL,
    slug_path   TEXT NOT NULL,
    ordinal     INTEGER NOT NULL,
    title       TEXT,
    url         TEXT,
    section     TEXT,
    breadcrumb  TEXT NOT NULL,
    text        TEXT NOT NULL,
    context     TEXT NOT NULL,
    embedding   BLOB NOT NULL,
    model       TEXT NOT NULL,
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS chunks_page ON chunks(project, slug_path);
"""
# Metadata columns, all refreshed on every run without a model call. Added with ALTER TABLE so a
# store built before they existed keeps its paid-for contexts and embeddings.
META_COLUMNS = {
    "product_name": "TEXT",       # "AI Scheduling"
    "page_kind": "TEXT",          # content | release-notes | faq | support | api   (Cortex sectionType)
    "node_type": "TEXT",          # page | category | api_endpoint                  (Cortex nodeType)
    "chunk_type": "TEXT",         # section | faq_question | api_endpoint
    "feature_area": "TEXT",       # folder the page sits in, e.g. set-goals-and-caps
    "node_id": "TEXT",            # Cortex's stable page id; survives renames
    "page_updated_at": "TEXT",    # Cortex updatedAt
    "page_content_hash": "TEXT",  # Cortex contentHash of the whole page
}

# A TOPIC LINE, not a sentence about the chunk. Asked for "one or two sentences situating the
# chunk", gemini-3.5-flash-lite opened 41% of 4,027 contexts with "This chunk belongs to..." even
# when told not to, and gemini-3.6-flash did the same on 8 of 10 (2026-12-15): describing where a
# piece sits invites talking about the document. Asking for a title-like noun phrase about the
# SUBJECT came back clean on 10 of 10 with the cheap model.
CONTEXT_PROMPT = """You are indexing Joveo's product documentation for search.

Below is one documentation page, then one chunk taken from it. Write the chunk's topic line: a
descriptive title for what the chunk is about, as a noun phrase of 8 to 25 words. Name the product
and the feature, then what the chunk covers, resolving anything the chunk only refers to
indirectly. It describes the subject, never the document: it must not mention a page, section,
chunk, documentation or release notes. Use only what the page says.

Return JSON: {{"topic": "<topic line>"}}

PAGE ({product} > {title}):
{page}

CHUNK ({breadcrumb}):
{chunk}"""


# A context that talks about the document instead of the subject ("This chunk belongs to ...").
META_CONTEXT = re.compile(r"\b(this|the) (chunk|section|page|documentation|excerpt|part of)\b", re.I)


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def migrate(con: sqlite3.Connection) -> None:
    con.executescript(SCHEMA)
    have = {r[1] for r in con.execute("PRAGMA table_info(chunks)")}
    for col, typ in META_COLUMNS.items():
        if col not in have:
            con.execute(f"ALTER TABLE chunks ADD COLUMN {col} {typ}")
    con.execute("CREATE INDEX IF NOT EXISTS chunks_filter ON chunks(project, page_kind, chunk_type)")
    con.commit()


def metadata(c: Chunk, page: dict, product: str) -> dict:
    crumbs = c.breadcrumb.split(" > ")
    return {
        "project": c.project, "slug_path": c.slug_path, "ordinal": c.ordinal,
        "title": page.get("title"), "url": page.get("url"),
        "section": " > ".join(crumbs[2:]),
        "product_name": product, "page_kind": page.get("sectionType"), "node_type": page.get("nodeType"),
        "chunk_type": c.chunk_type, "feature_area": feature_area(c.slug_path),
        "node_id": page.get("nodeId"), "page_updated_at": page.get("updatedAt"),
        "page_content_hash": page.get("contentHash"),
    }


def desired_chunks() -> tuple[dict[str, tuple[Chunk, dict]], dict]:
    pages = json.loads((KB / "pages.json").read_text())
    state = json.loads((KB / "state.json").read_text())
    names = state.get("projects", {})
    out: dict[str, tuple[Chunk, dict]] = {}
    for page in pages.values():
        for c in page_chunks(page, names.get(page["project"])):
            out[c.key] = (c, page)
    return out, names


def make_one(gw, c: Chunk, page: dict, product: str) -> tuple[str, np.ndarray]:
    words = (page.get("body") or "").split()
    page_text = " ".join(words[:PAGE_WORDS_FOR_CONTEXT]) or c.text
    parsed, _ = gw.chat_json(CONTEXT_PROMPT.format(
        product=product, title=page.get("title") or page["slugPath"], page=page_text,
        breadcrumb=c.breadcrumb, chunk=c.text), max_tokens=400)
    context = str(parsed.get("topic", "")).strip()
    if not context:
        raise RuntimeError(f"empty context for {c.project}/{c.slug_path} #{c.ordinal}")
    vec = np.asarray(gw.embed_one(embedding_text(c.breadcrumb, context, c.text)), dtype=np.float32)
    return context, vec


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="count new/kept/removed; no model calls, no writes")
    ap.add_argument("--redo-contexts", choices=["meta", "all"],
                    help="regenerate stored contexts (and re-embed): 'meta' = only those that talk about "
                         "the document ('This chunk belongs to...'), 'all' = every chunk")
    args = ap.parse_args()

    # One run at a time: a second copy would pay for the same chunks twice. Busy is a FAILURE
    # exit, not success: the daily job loads the store into production after this step, and an
    # exit 0 here let it load a store another run was still building (found in review).
    lock = open(KB / ".chunk.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("another chunk_cortex run is in progress; not touching the store", file=sys.stderr)
        sys.exit(LOCK_BUSY_EXIT)

    want, names = desired_chunks()
    con = sqlite3.connect(DB)
    migrate(con)
    have = {k for (k,) in con.execute("SELECT chunk_key FROM chunks")}
    new, kept, gone = [k for k in want if k not in have], [k for k in want if k in have], have - set(want)
    print(f"chunks wanted {len(want)}: new {len(new)}, kept {len(kept)}, to remove {len(gone)}")
    if args.dry_run:
        return

    product = lambda c: names.get(c.project, c.project)  # noqa: E731

    def remove_gone() -> None:
        # Only once every replacement is stored: deleting first left a changed page with neither
        # its old chunks nor its new ones for as long as the run took (found in review).
        con.executemany("DELETE FROM chunks WHERE chunk_key = ?", [(k,) for k in gone])
        con.commit()
        if gone:
            print(f"removed {len(gone)} chunks no page produces any more")

    for k in kept:
        c, page = want[k]
        meta = metadata(c, page, product(c))
        con.execute(f"UPDATE chunks SET {', '.join(f'{col}=?' for col in meta)} WHERE chunk_key=?",
                    [*meta.values(), k])
    con.commit()
    redo: list[str] = []
    if args.redo_contexts:
        stored = dict(con.execute("SELECT chunk_key, context FROM chunks"))
        redo = [k for k in kept if args.redo_contexts == "all" or META_CONTEXT.search(stored[k])]
        print(f"regenerating {len(redo)} stored contexts ({args.redo_contexts})")
    work = new + redo
    if not work:
        print("nothing new to embed")
        remove_gone()
        return

    from shared.gateway import EMBED_MODEL, GatewayClient
    gw = GatewayClient()
    done = failed = 0
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futs = {pool.submit(make_one, gw, *want[k], product(want[k][0])): k for k in work}
        for fut in as_completed(futs):
            k = futs[fut]
            c, page = want[k]
            try:
                context, vec = fut.result()
            except Exception as e:  # one bad chunk must not lose the rest; it is retried next run
                failed += 1
                print(f"  FAILED {c.project}/{c.slug_path} #{c.ordinal}: {type(e).__name__}: {str(e)[:160]}")
                continue
            row = {"chunk_key": k, **metadata(c, page, product(c)), "breadcrumb": c.breadcrumb,
                   "text": c.text, "context": context, "embedding": vec.tobytes(),
                   "model": EMBED_MODEL, "created_at": now()}
            con.execute(f"INSERT OR REPLACE INTO chunks ({', '.join(row)}) "
                        f"VALUES ({', '.join('?' * len(row))})", list(row.values()))
            con.commit()
            done += 1
            if done % 100 == 0:
                print(f"  {done}/{len(work)} embedded", flush=True)
    if failed:
        # keep the old chunks: a page whose replacement failed still has its previous version
        print(f"embedded {done}, {failed} failed (retried next run); old chunks kept until they succeed")
        sys.exit(1)
    remove_gone()
    total = con.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
    print(f"embedded {done} new chunks; {total} chunks stored")


if __name__ == "__main__":
    main()
