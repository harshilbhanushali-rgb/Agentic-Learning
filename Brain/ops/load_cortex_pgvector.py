#!/usr/bin/env python3
"""Mirror the Cortex doc chunks (Brain/cortex_kb/chunks.db) into Postgres: brain.cortex_chunks.

    python ops/load_cortex_pgvector.py            # DRY RUN: read both sides, print the plan
    python ops/load_cortex_pgvector.py --apply    # write it, in one transaction

The SQLite store built by ops/chunk_cortex.py is the source of truth; Postgres is reconciled to
it BY chunk_key (a hash of project, page, breadcrumb and text):

  - a key only SQLite has is INSERTED;
  - a key only Postgres has is DELETED;
  - a key both have whose embedding changed (chunk_cortex.py --redo-contexts) is REPLACED,
    the whole row, embedding included;
  - a key both have with the same embedding but other columns changed (position, title, page
    dates...) is UPDATED in place, WITHOUT touching the embedding;
  - anything else is left alone. An unchanged embedding is never rewritten.

"Same embedding" is decided by `embedding_sha256`, the SHA-256 of the float32 bytes in SQLite,
stored beside each row: nothing has to read 4,000 vectors back out of Postgres to compare.

GUARDS, all checked before anything is written: an empty SQLite store is refused (it would
empty production); deleting more than half of what Postgres holds is refused unless
--allow-large-delete (a broken sync should not wipe the docs); every vector must be 3072
finite float32s from one model. After writing, a few rows are read back and must equal the
source bit for bit, and the row count must equal the source's, or the transaction rolls back.

THE URL COMES FROM Brain/.env, NEVER THE COMMAND LINE (CLAUDE.md, "Secrets"): `--url-env` names
the variable, default ASK_NAREN_CORTEX_LOADER_URL -- the ask_naren_cortex_loader login from
migration 0004, which can change brain.cortex_chunks and nothing else. RDS URLs are upgraded to
verified TLS by ask_naren.db.connection_url, like every other connection to that database.
Migration 0004 and grants.sql must have been applied first (ask_naren.db.migrate).
"""
from __future__ import annotations

import argparse
import hashlib
import os
import sqlite3
import struct
import sys
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path

import numpy as np

BRAIN = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BRAIN))

URL_ENV = "ASK_NAREN_CORTEX_LOADER_URL"
DEFAULT_DB = BRAIN / "cortex_kb" / "chunks.db"
TABLE = "brain.cortex_chunks"
WIDTH = 3072
MAX_DELETE_SHARE = 0.5
READ_BACK = 3
# Any constant works; it only has to be the same in every run. Two loads never interleave.
LOCK_KEY = 0x434F5254  # "CORT"

# Every column copied from SQLite apart from the embedding, in the table's order.
ROW_COLUMNS = ("chunk_key", "project", "slug_path", "ordinal", "title", "url", "section",
               "breadcrumb", "text", "context", "model", "created_at", "product_name",
               "page_kind", "node_type", "chunk_type", "feature_area", "node_id",
               "page_updated_at", "page_content_hash")
# What is compared on a key both sides hold. breadcrumb and text are left out: they are part of
# the key's own hash, so a kept key cannot have changed them, and reading them back is ~10 MB.
COMPARED = tuple(c for c in ROW_COLUMNS if c not in ("chunk_key", "breadcrumb", "text"))
INSERT_COLUMNS = ROW_COLUMNS + ("embedding", "embedding_sha256")


class Refused(Exception):
    """A reconcile that must not go ahead. Nothing has been written when this is raised."""


# ---------------------------------------------------------------------------------------
# the plan: pure, no I/O
# ---------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Plan:
    insert: tuple[str, ...]    # only in SQLite
    replace: tuple[str, ...]   # in both; embedding changed -> whole row rewritten
    update: tuple[str, ...]    # in both; same embedding, other columns changed
    delete: tuple[str, ...]    # only in Postgres
    unchanged: int

    def summary(self) -> str:
        return (f"insert {len(self.insert)}, re-embed {len(self.replace)}, "
                f"update metadata {len(self.update)}, delete {len(self.delete)}, "
                f"unchanged {self.unchanged}")

    @property
    def writes(self) -> int:
        return len(self.insert) + len(self.replace) + len(self.update) + len(self.delete)


def plan_reconcile(source: Mapping[str, Mapping], target: Mapping[str, Mapping]) -> Plan:
    """What turns `target` into `source`. Both map chunk_key -> row; a row needs the COMPARED
    columns and `embedding_sha256`."""
    insert, replace, update, unchanged = [], [], [], 0
    for key, row in source.items():
        have = target.get(key)
        if have is None:
            insert.append(key)
        elif have["embedding_sha256"] != row["embedding_sha256"]:
            replace.append(key)
        elif any(have[c] != row[c] for c in COMPARED):
            update.append(key)
        else:
            unchanged += 1
    delete = [k for k in target if k not in source]
    return Plan(tuple(sorted(insert)), tuple(sorted(replace)), tuple(sorted(update)),
                tuple(sorted(delete)), unchanged)


def check_plan(plan: Plan, *, source_rows: int, target_rows: int,
               allow_large_delete: bool = False) -> None:
    if source_rows == 0:
        raise Refused("the SQLite store holds no chunks -- loading it would empty production. "
                      "Run ops/chunk_cortex.py first.")
    if (not allow_large_delete and target_rows
            and len(plan.delete) > MAX_DELETE_SHARE * target_rows):
        raise Refused(f"this would delete {len(plan.delete)} of the {target_rows} chunks in "
                      f"{TABLE} (more than {MAX_DELETE_SHARE:.0%}). If the docs really shrank "
                      f"that much, re-run with --allow-large-delete.")


def validate_source(rows: Mapping[str, Mapping]) -> None:
    """Every vector 3072 finite float32s, and one model across the store: a second model's
    vectors live in another space, and search would rank them against the wrong queries."""
    models = {r["model"] for r in rows.values()}
    if len(models) > 1:
        raise Refused(f"the SQLite store mixes embedding models {sorted(models)}")
    for key, r in rows.items():
        blob = r["embedding"]
        if len(blob) != WIDTH * 4:
            raise Refused(f"chunk {key}: embedding is {len(blob)} bytes, expected {WIDTH * 4} "
                          f"({WIDTH} float32s)")
        if not np.isfinite(np.frombuffer(blob, dtype=np.float32)).all():
            raise Refused(f"chunk {key}: embedding holds NaN or infinity")


def embedding_sha256(blob: bytes) -> str:
    return hashlib.sha256(blob).hexdigest()


# ---------------------------------------------------------------------------------------
# COPY ... (FORMAT BINARY): the same encoding ops/copy_brain_to_rds.py uses for trigger_vectors
# ---------------------------------------------------------------------------------------

def _text(value) -> bytes:
    if value is None:
        return struct.pack("!i", -1)
    b = str(value).encode("utf-8")
    return struct.pack("!i", len(b)) + b


def _int4(value) -> bytes:
    return struct.pack("!ii", 4, int(value))


def _vector(blob: bytes) -> bytes:
    """pgvector's binary form: int16 dims, int16 unused, then big-endian float4s."""
    vec = np.frombuffer(blob, dtype=np.float32)
    body = struct.pack("!hh", len(vec), 0) + vec.astype(">f4").tobytes()
    return struct.pack("!i", len(body)) + body


def copy_payload(rows: Iterable[Mapping]) -> Iterator[bytes]:
    """The INSERT_COLUMNS of each row, as Postgres's binary COPY stream."""
    yield b"PGCOPY\n\xff\r\n\x00" + struct.pack("!ii", 0, 0)
    for r in rows:
        buf = bytearray(struct.pack("!h", len(INSERT_COLUMNS)))
        for col in INSERT_COLUMNS:
            if col == "ordinal":
                buf += _int4(r[col])
            elif col == "embedding":
                buf += _vector(r[col])
            else:
                buf += _text(r[col])
        yield bytes(buf)
    yield struct.pack("!h", -1)


def update_sql() -> str:
    """The metadata UPDATE. It names neither `embedding` nor `embedding_sha256`, by design."""
    sets = ", ".join(f"{c} = %s" for c in COMPARED)
    return f"update {TABLE} set {sets}, loaded_at = now() where chunk_key = %s"


# ---------------------------------------------------------------------------------------
# I/O
# ---------------------------------------------------------------------------------------

def read_source(db_path: Path) -> dict[str, dict]:
    if not db_path.is_file():
        raise Refused(f"no SQLite store at {db_path}; run ops/chunk_cortex.py first")
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        cur = con.execute(f"select {', '.join(ROW_COLUMNS)}, embedding from chunks")
        names = [d[0] for d in cur.description]
        rows = {}
        for values in cur:
            row = dict(zip(names, values))
            row["embedding_sha256"] = embedding_sha256(row["embedding"])
            rows[row["chunk_key"]] = row
        return rows
    finally:
        con.close()


def read_target(conn) -> dict[str, dict]:
    if conn.execute("select to_regclass(%s)", (TABLE,)).fetchone()[0] is None:
        raise Refused(f"{TABLE} does not exist -- apply migration 0004 and grants.sql first "
                      f"(python -m ask_naren.db.migrate)")
    cols = ("chunk_key",) + COMPARED + ("embedding_sha256",)
    rows = conn.execute(f"select {', '.join(cols)} from {TABLE}").fetchall()
    return {r[0]: dict(zip(cols, r)) for r in rows}


def write(conn, plan: Plan, source: Mapping[str, Mapping]) -> None:
    """Apply `plan` inside the caller's transaction."""
    gone = list(plan.delete) + list(plan.replace)
    if gone:
        conn.execute(f"delete from {TABLE} where chunk_key = any(%s)", (gone,))
    fresh = list(plan.insert) + list(plan.replace)
    if fresh:
        with conn.cursor().copy(f"copy {TABLE} ({', '.join(INSERT_COLUMNS)}) "
                                f"from stdin (format binary)") as inp:
            for part in copy_payload(source[k] for k in fresh):
                inp.write(part)
    if plan.update:
        with conn.cursor() as cur:
            cur.executemany(update_sql(),
                            [[*(source[k][c] for c in COMPARED), k] for k in plan.update])


def read_back(conn, plan: Plan, source: Mapping[str, Mapping]) -> None:
    """The stored vectors of a few written rows must equal the source's float32s exactly, and
    the table must hold exactly the source's keys. pgvector prints float4s in shortest
    round-trip form, so text -> float32 is lossless."""
    sample = (list(plan.insert) + list(plan.replace))[:READ_BACK]
    if sample:
        got = dict(conn.execute(f"select chunk_key, embedding::text from {TABLE} "
                                f"where chunk_key = any(%s)", (sample,)).fetchall())
        for k in sample:
            stored = np.array(got[k].strip("[]").split(","), dtype=np.float32)
            if not np.array_equal(stored, np.frombuffer(source[k]["embedding"], dtype=np.float32)):
                raise Refused(f"chunk {k}: the vector read back differs from the source")
    n = conn.execute(f"select count(*) from {TABLE}").fetchone()[0]
    if n != len(source):
        raise Refused(f"{TABLE} holds {n} rows after the load, expected {len(source)}")


def run(url: str, db_path: Path, *, apply: bool, allow_large_delete: bool) -> Plan:
    import psycopg

    from ask_naren.db import connection_url, redacted

    source = read_source(db_path)
    validate_source(source)
    print(f"[cortex] source: {len(source)} chunks in {db_path}")
    print(f"[cortex] target: {redacted(url)} {TABLE}")
    # NOT autocommit: everything below is one transaction, committed only at the very end.
    with psycopg.connect(connection_url(url), connect_timeout=15) as conn:
        if not apply:
            conn.read_only = True
        else:
            conn.execute("select pg_advisory_xact_lock(%s)", (LOCK_KEY,))
        target = read_target(conn)
        plan = plan_reconcile(source, target)
        print(f"[cortex] target holds {len(target)} rows")
        print(f"[cortex] plan: {plan.summary()}")
        check_plan(plan, source_rows=len(source), target_rows=len(target),
                   allow_large_delete=allow_large_delete)
        if not apply:
            conn.rollback()
            print("[cortex] dry run: nothing written (pass --apply to write)")
            return plan
        if not plan.writes:
            conn.rollback()
            print("[cortex] already current: nothing to write")
            return plan
        write(conn, plan, source)
        read_back(conn, plan, source)
        conn.commit()
    print(f"[cortex] applied: {plan.summary()}")
    return plan


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true", help="write the plan (default: dry run)")
    ap.add_argument("--allow-large-delete", action="store_true",
                    help=f"allow deleting more than {MAX_DELETE_SHARE:.0%}% of the stored chunks")
    ap.add_argument("--url-env", default=URL_ENV,
                    help="environment variable holding the database URL (never the URL itself)")
    ap.add_argument("--db", type=Path, default=DEFAULT_DB, help="the SQLite chunk store")
    args = ap.parse_args(argv)

    from dotenv import load_dotenv
    load_dotenv(BRAIN / ".env")
    url = os.environ.get(args.url_env)
    if not url:
        raise SystemExit(f"ERROR: {args.url_env} is not set (environment or {BRAIN / '.env'})")
    try:
        run(url, args.db, apply=args.apply, allow_large_delete=args.allow_large_delete)
    except Refused as refusal:
        raise SystemExit(f"ERROR: {refusal}") from None
    return 0


if __name__ == "__main__":
    sys.exit(main())
