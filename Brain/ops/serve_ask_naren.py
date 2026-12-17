#!/usr/bin/env python3
"""Runs the Ask Naren service: a CSM's situation in, a grounded answer or a decline out.

Run from Brain/ with the venv active and the Joveo VPN up (generation and any novel
embedding go through the gateway):

    python ops/serve_ask_naren.py                          # serve on 127.0.0.1:8787
    python ops/serve_ask_naren.py --port 9000
    python ops/serve_ask_naren.py --ask "client says our cost per hire is way too high"

`--ask` answers one situation, prints the response as JSON and exits -- the cheapest way to
verify the whole path end to end without a browser or a frontend.

WHAT THIS PROCESS DOES AND DOES NOT TOUCH:

  * Postgres is read ONCE, through a connection Postgres itself refuses to write through,
    and that connection is CLOSED before the first request is served. The service holds no
    database handle at all while answering, which is a stronger guarantee than read-only:
    Ask Naren cannot write to Brain's pipeline because it is not connected to it. Matches
    CONTEXT-MAP.md's stated Ask Naren -> Brain relationship.

  * The coachable pool is loaded and deduped ONCE here at startup, not per request. Brain's
    pipeline runs are manual batches, so the pool only changes when someone re-runs a layer
    -- restart the service to pick that up.

  * It is NOT embedded. Every vector operation runs in Pinecone (ADR 0008), so startup is a
    Postgres read plus a coverage check, and this process holds NO VECTORS (79.8 MB -> 0).
    Startup is dominated by the Postgres read in both paths, so the gain is not wall-clock
    on a box with a warm local embed cache -- it is that a FRESH host no longer needs 6,496
    gateway embedding requests before it can serve. See ADR 0008.

  * Nothing is written to tuning.yaml, Pinecone, or any Brain table. The Pinecone index is
    QUERIED and its record ids are fetched; there is no upsert and no index creation here.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import random
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ask_naren import (api, citations, experts, rendering, responding, retrieval,  # noqa: E402
                       vector_store, verification)
from ask_naren.api import admission                    # noqa: E402
from ask_naren.db import connection_url, is_rds, redacted  # noqa: E402
from config import load_config                        # noqa: E402
from preprocessing import embedder                    # noqa: E402
from shared import storage                            # noqa: E402
from shared.gateway import (AsyncGatewayClient, EMBED_DIMENSIONS,  # noqa: E402
                            EMBED_MODEL)
from shared.tuning import get_tuning                 # noqa: E402

# No pinned IP since the 2026-10-10 Brain adoption: Neon DNS resolves again (verified for both
# databases), and the old pin 18.138.49.39 is the PRE-rebuild database's address -- pinned
# against the new host it fails channel binding. If the resolver ever refuses *.neon.tech
# again, pass --hostaddr <an IP of the live host>; `host` stays in the URL for SNI/SCRAM.
DEFAULT_HOSTADDR = ""

# Where the recorded participant sidecars live (`<stem>.speakers.json`, beside each
# transcript). They are the ONLY source that names the account for the ~31% of citable pairs
# whose call is an opaque UUID -- there is no meeting subject anywhere in the corpus. Read
# ONCE here at startup, the same lifetime as the pool; nothing is read while answering.
#
# These directories are gitignored and machine-local, so their absence must DEGRADE rather
# than break: without them every UUID call cites its raw filename, exactly as before issue #4.
SIDECAR_DIRS = ("recordings", "csm_recordings", "recordings_pull_keep", "recordings_pull_4yr")
# Other experts' sidecars, one folder per expert under this one (B7, 2026-12-03). Without
# them their UUID calls cite raw filenames and `where_else_seen` names no account for them.
EXPERT_SIDECAR_ROOT = "recordings_experts"

# THE PLAYBOOK SWITCH (issue #5, ADR 0001). OFF, and flipping it is a CODE EDIT here --
# deliberately not an env var, a CLI flag or a request field:
#
#   * a request field would let a CSM (or anything calling the endpoint) select an
#     unevaluated prompt variant, which is what the ticket forbids;
#   * an env var or CLI flag can be set by accident on a restart, and this variant has
#     MEASURED no lift (ADR 0001: paired delta -0.005 to -0.007, roughly 12x smaller than
#     the effect the instrument can resolve). Something with no measured benefit should not
#     be one typo away from serving CSMs.
#
# It is kept rather than deleted because Layer C's criterion quality is still moving, and a
# recalibration should be able to re-measure this without rebuilding the variant. Both
# prompts are byte-identical to the prototype ADR 0001 actually measured, so a re-measure
# compares against the recorded number instead of a drifted prompt.
PLAYBOOK_AUGMENTED = False

# ISSUE #25's THREE SWITCHES. Code edits for the reason PLAYBOOK_AUGMENTED is one. Separate
# so a measurement can tell which one moved an answer; turning one off restores exactly the
# pre-#25 behaviour of its part.
#
# ALL ON SINCE 2026-10-10, on the measurement in ask-naren/audit/README.md ("Issue #25"):
# intake sets unchanged (threaded 10/11, carried 42/44, zero false carries), #49's six
# questions 6/18 -> 12/18 right, the 36-situation audit rescued 4 right for 1 wrong, and the
# live conversation test was 6 turns better and 1 worse with no timeouts. Known cost: a
# question the corpus cannot answer can now get a wrong answer instead of a decline.
#
# SEARCH_FROM_CONVERSATION: a message that leans on the conversation ("the ats one") is
# searched with a search intake writes from the CSM's own earlier words, and a follow-up the
# carried exchange cannot answer is searched instead of declined. It relaxes ADR 0006 under
# a check (responding._guarded 7).
#
# ANSWER_SEES_CONVERSATION: the answer model sees the conversation and the whole message,
# not only the words searched on.
#
# WIDE_RETRY: a "no close match" from the nearest exchange is retried once with the nearest
# 20, when at least 15s of the deadline are left, and abandoned for the first decline if it
# is still running 2s before the deadline. Never touches a first answer. OFF since
# ANSWER_SHORTLIST_K below shows 20 from the start, and a retry can add nothing then.
#
# ANSWER_SHORTLIST_K: how many of the nearest exchanges the answer model is shown at once.
# 20 SINCE 2026-10-10, ON THE REBUILT BRAIN. Measured on 36 questions in one blind read
# (ask-naren/audit/README.md, "The rebuilt Brain"): top 20 from the start 23 right, 1 wrong,
# 12 declined, median 11.5s, ~36 calls -- against nearest 1 then 20 on a decline, 25 right,
# 1 wrong, 10 declined, median 17.2s with one answer at 30.0s, ~60 calls. Equal on rightness
# (the reader alone moved 3 between reads), faster, no second generation near the deadline.
# On this Brain only 6 of 24 answers came from the nearest exchange, and 8 from ranks 11-20.
# 1 restores the nearest-only first attempt (then turn WIDE_RETRY back on).
SEARCH_FROM_CONVERSATION = True
ANSWER_SEES_CONVERSATION = True
WIDE_RETRY = False
ANSWER_SHORTLIST_K = 20

# PLAN -> GATHER -> WRITE (`ask_naren/composing.py`, 2026-10-10). On, every message is planned
# into one to four searches, the nearest exchanges and the whole playbooks they land in are
# gathered, and one writer answers from all of it -- the intent router and the four switches
# above no longer run. NOT YET BLIND-READ against the router: turned on so the CSM-facing
# rigidity can be judged live. False restores the router exactly.
COMPOSE = True

# PRODUCT DOCS (ADR 0020, decided 2026-12-15): with COMPOSE on, the same searches also find the
# nearest chunks of Joveo's published product docs (Cortex), the writer sees them in their own
# labelled block, and an answer may rest on them -- cited as docs, never as a call. OFF until the
# golden set is run docs off vs on. The chunks are read from the local store built by
# ops/chunk_cortex.py (CORTEX_CHUNKS_DB overrides the path); production reads them from
# brain.cortex_chunks once that store is loaded. False is exactly the path before docs existed.
PRODUCT_DOCS = False

# THE VECTOR STORE, and the rollback switch for ADR 0008. "pinecone" ships; "memory"
# restores the pre-0008 behaviour exactly -- embed the whole pool at startup and search a
# numpy matrix in-process.
#
# A CODE EDIT rather than an env var or a CLI flag, for the same reason PLAYBOOK_AUGMENTED
# is one: an env var can be set by accident on a restart, and which store is live decides
# whether the process needs Pinecone reachable to answer at all. That is not a thing to
# discover from a shell history.
VECTOR_STORE = "pinecone"

# The 3072-dim index, and NOT config.pinecone_index_name -- which is `narens-brain`, the
# 768-dim bge-era index that .env still points at and that main.py/ops/run_ego_trap.py
# still call init_index on. Ask Naren's pool is gemini-embedding-2 at 3072, so reading the
# 768 index would be a dimension error at best and a silently truncated match at worst.
# Same constant, same value, as ops/ship_layer_b.py's INDEX_3072 -- the job that populates
# it. Pinecone dimension is immutable, so this is a name to keep in step, not a config knob.
# ADOPTED 2026-10-10: the rebuilt Brain's index. It moves TOGETHER with DATABASE_URL -- vector
# ids are the kb_pairs serials of the database that shipped them. `narens-brain-3072` is the
# pre-rebuild Brain's (rollback: both back together).
VECTOR_INDEX_NAME = "narens-brain-rebuild-3072"

# SINCE 2026-11-11 THE BRAIN DATABASE NAMES ITS OWN INDEX, and VECTOR_INDEX_NAME is only the
# fallback for a database that does not. Vector ids are that database's kb_pairs serials, so
# a database and an index work only as a pair; with the name in code and the URL in the
# deployment's environment, switching one without the other served one Brain's texts under
# another's ranking -- silently. A `brain_meta` row (key `vector_index`) makes them ONE
# switch: restore a database and its index comes with it, including on rollback (the
# pre-2026-11-11 Brain has no table, so it falls back to the constant it was built with).
def _vector_index_for(conn) -> str:
    return _brain_setting(conn, "vector_index") or VECTOR_INDEX_NAME


# AND SINCE THE MOVE TO RDS, WHICH STORE. The same argument one step further: a Brain copied
# into Postgres on RDS carries its vectors in the same database (pgvector), and
# ops/copy_brain_to_rds.py writes `vector_store = pgvector` into its brain_meta. A Neon Brain
# has no such row and keeps searching Pinecone. So DATABASE_URL alone decides, and rolling
# back to Neon + Pinecone is pointing it back -- no code edit, no second switch to forget.
# The VECTOR_STORE constant above still overrides with "memory", the code-edit rollback.
def _vector_store_for(conn) -> str:
    if VECTOR_STORE == "memory":
        return "memory"
    return _brain_setting(conn, "vector_store") or VECTOR_STORE


def _brain_setting(conn, key: str) -> str | None:
    """A `brain_meta` value, or None. The table is found through the search path -- `public`
    on Neon, `brain` on RDS -- never by a hard-coded schema."""
    if conn.execute("SELECT to_regclass('brain_meta')").fetchone()[0] is None:
        return None
    row = conn.execute("SELECT value FROM brain_meta WHERE key = %s", (key,)).fetchone()
    return row[0] if row and row[0] else None

# How many pool identifiers the startup guard checks against the store. 1,000 of 6,496 --
# about 15% of the pool -- costs ~1.7s because the check transfers no vectors. The sample is
# random per start, so repeated restarts widen the coverage actually checked, and
# ops/check_vector_coverage.py does the full 6,496 after a layer ships.
COVERAGE_SAMPLE = 1000


def _connect_read_only(database_url: str, hostaddr: str | None):
    """A connection Postgres refuses to write through -- lifted from
    calibration/probe_retrieval_gate.py's `_connect_read_only`.

    close() is wrapped to RESET the session setting first. Neon's pooled
    endpoint reuses the same backend server connection across unrelated
    clients (PgBouncer transaction pooling) -- SET SESSION here, left in
    place, silently poisons whichever client gets this backend NEXT.
    Measured 2026-08-26: this is what made Brain's Layer D regrade see the
    whole database as read-only, repeatedly, with no write ever attempted on
    THIS connection's own session -- confirmed by reproducing the leak
    directly and then flushing the poisoned pool back to 'off'.
    """
    rds = is_rds(database_url)
    # The pinned IP is a Neon workaround; on RDS it would point the right name at a wrong
    # address. RDS URLs are instead upgraded to a VERIFIED TLS connection (ask_naren/db).
    if hostaddr and not rds and "hostaddr=" not in database_url:
        database_url += ("&" if "?" in database_url else "?") + f"hostaddr={hostaddr}"
        print(f"[dns] hostaddr={hostaddr} (host kept in the URL for SNI/SCRAM)")
    conn = storage.get_connection(connection_url(database_url))
    if rds:
        # Brain lives in `brain` on RDS, beside another application's `public`. The
        # ask_naren_service role already has this search path; setting it here too means a
        # broader login (an operator's) still reads Brain and never the other app's tables.
        # A direct connection, not a transaction pooler, so a session setting is safe here.
        conn.execute("SET search_path = brain, extensions")
        # The role's 30s statement_timeout guards SEARCHES. This connection does the startup
        # bulk read (all of kb_pairs, ~8 MB of text), and a statement's clock includes sending
        # its rows to a slow client: from a laptop ~200 ms from us-east-1 it was cancelled at
        # 30s (2026-11-23). Lifted for this one read-only session, which is closed before
        # serving; the search pool keeps the role's limit.
        conn.execute("SET statement_timeout = '5min'")
        # NEVER AS AN ADMIN ON RDS. The platform puts the master URL in POSTGRES_URL beside
        # DATABASE_URL (2026-11-24); copied into the wrong one, the service would run with
        # every privilege on a database it shares, and nothing else would notice. The web app
        # refuses the same thing (frontend/src/server/privilege.ts). Not checked on Neon,
        # where the Brain has always been read as its owner.
        elevated = conn.execute(
            """select (r.rolsuper or r.rolcreaterole or r.rolcreatedb or r.rolbypassrls)
                      or exists (select 1 from pg_roles s
                                 where s.rolname in ('rds_superuser', 'pg_write_all_data')
                                   and pg_has_role(current_user, s.oid, 'MEMBER'))
               from pg_roles r where r.rolname = current_user""").fetchone()[0]
        if elevated:
            conn.close()
            raise SystemExit("ERROR: DATABASE_URL logs in as an ADMIN on RDS. Ask Naren must "
                             "use the read-only ask_naren_service login -- never POSTGRES_URL "
                             "or the master user.")
    conn.execute("SET SESSION default_transaction_read_only = on")
    ro = conn.execute("SELECT current_setting('default_transaction_read_only')").fetchone()[0]
    if ro != "on":
        raise RuntimeError(f"read-only enforcement failed: setting is {ro!r}")
    _real_close = conn.close
    def _close_and_reset():
        try:
            conn.execute("SET SESSION default_transaction_read_only = off")
        except Exception:
            pass  # best-effort: the connection may already be broken/closed
        _real_close()
    conn.close = _close_and_reset
    return conn


async def build_pool(hostaddr: str | None):
    """The pool, and (only when the playbook switch is on) the key moves per scenario.

    Both are read in ONE connection window, which is then closed before the first request is
    served -- the property this whole module is built around. A playbook cannot be fetched
    per request because there is no database handle to fetch it with, which is why
    answer_situation takes a `moves_for` function rather than looking one up itself.
    """
    config = load_config()
    conn = _connect_read_only(config.database_url, hostaddr)
    moves_by_scenario: dict[str, list] = {}
    playbooks_by_scenario: dict[str, dict] = {}
    try:
        pairs = retrieval.load_coachable_pairs(conn)
        if PLAYBOOK_AUGMENTED:
            moves_by_scenario = _load_key_moves(conn, pairs)
        playbooks_by_scenario = _load_playbooks(conn, pairs)
        coachable_scenarios = _load_coachable_scenarios(conn)
        following_by_pair = _load_call_adjacency(conn, pairs)
        index_name = _vector_index_for(conn)
        store_kind = _vector_store_for(conn)
        # In the same window as everything else, so no question ever needs a database handle.
        docs = _load_docs(conn) if PRODUCT_DOCS and COMPOSE else None
    finally:
        conn.close()
    if not pairs:
        raise SystemExit("ERROR: no coachable kb_pairs found -- refusing to serve a tool "
                         "that can only decline.")
    print(f"[pool] {len(pairs)} coachable kb_pairs after content dedup", flush=True)
    scenario_keys = sorted({p["scenario_key"] for p in pairs})
    store = await _build_store(config, pairs, scenario_keys, index_name, store_kind)
    pool = retrieval.RetrievalPool(pairs, store=store)
    print(f"[pool] ready: {len(pool)} pairs across {len(scenario_keys)} coachable scenarios",
          flush=True)
    return (pool, moves_by_scenario, playbooks_by_scenario,
            coachable_scenarios, following_by_pair,
            _verifier(store, store_kind, pairs, config.database_url), docs)


def _verifier(store, store_kind: str, pairs: list[dict], database_url: str):
    """GET /verify for this process: the full check on pgvector, a short note otherwise."""
    if store_kind != "pgvector":
        return lambda: verification.not_verifiable(store_kind)
    cfg = get_tuning().embedding
    dims = cfg.gemini_dimensions or EMBED_DIMENSIONS
    return lambda: verification.verify_pgvector(
        store, pairs, database=redacted(database_url), expected_dims=dims)


def _load_coachable_scenarios(conn) -> list[dict]:
    """The Layer A rows `discovery` and `frequency` render (issue #19).

    COACHABLE ONLY, and filtered through `retrieval.coachable_scenario_keys` rather than by
    reading `is_coachable` here -- that function delegates to `shared.relative_match`, which
    Brain calls the one definition of "this scenario is a sink". A second definition that
    agrees today is the latent bug `retrieval.py` warns about, and a list a CSM reads of
    what the tool covers is a poor place to discover one.
    """
    scenarios = storage.get_scenarios(conn)
    coachable = set(retrieval.coachable_scenario_keys(scenarios))
    rows = [s for s in scenarios if s["scenario_key"] in coachable]
    print(f"[layer-a] {len(rows)} coachable scenarios loaded for discovery/frequency",
          flush=True)
    return rows


def _load_call_adjacency(conn, pairs: list[dict]) -> dict[int, list[dict]]:
    """`pair_id` -> the exchanges that came AFTER it in the same call (issue #20).

    Built once at startup because the service holds no database handle while answering, and
    "how did that conversation continue" is a question about a row nobody retrieved.

    NOT FILTERED TO COACHABLE. The next thing said is frequently a logistics or backchannel
    turn Layer A sinks, and skipping those would silently present a LATER exchange as the
    adjacent one -- "the next thing we happen to cover" wearing the label "what happened
    next". `storage.get_call_pairs` returns everything for exactly this reason.

    WHAT THIS ACTUALLY HOLDS, because the obvious reading is wrong. `NEXT_EXCHANGES` bounds
    the LENGTH of each list, not what stays resident: the slices hold REFERENCES, so every
    row that is anyone's successor is retained -- which is nearly the whole `kb_pairs`
    corpus, its text included, alongside the pool's own copy of the coachable rows. ADR 0008
    banked "the process holds NO vectors (79.8 MB -> 0)", so a second corpus arriving quietly
    through the back door is exactly the thing worth stating rather than glossing. Measured
    at startup and printed below.

    Keys are restricted to POOL pairs. Only a pool pair can be retrieved, so only a pool
    pair can ever be the subject of "what happened next" -- an entry for anything else is a
    lookup nothing will perform.
    """
    pool_ids = {p["pair_id"] for p in pairs}
    following: dict[int, list[dict]] = {}
    by_call: dict[str, list[dict]] = {}
    for row in storage.get_call_pairs(conn):
        by_call.setdefault(row["call_filename"], []).append(row)
    for rows in by_call.values():
        # get_call_pairs already orders by (filename, turn_index); this only guards a caller
        # that changes that ordering, since adjacency read out of order is silently wrong.
        rows.sort(key=lambda r: r["turn_index"])
        for i, row in enumerate(rows):
            if row["pair_id"] not in pool_ids:
                continue
            nxt = rows[i + 1:i + 1 + rendering.NEXT_EXCHANGES]
            if nxt:
                following[row["pair_id"]] = nxt
    # Counted by identity, because the same row is the successor of at most a couple of
    # others and double-counting it would overstate what is resident.
    retained = {id(r): r for rows in following.values() for r in rows}
    held_mb = sum(len(r["trigger_text"] or "") + len(r["response_text"] or "")
                  for r in retained.values()) / 1_000_000
    print(f"[adjacency] {len(following)} pool exchanges have a following turn, across "
          f"{len(by_call)} calls; {len(retained)} rows retained, ~{held_mb:.1f} MB of text",
          flush=True)
    return following


def _load_playbooks(conn, pairs: list[dict]) -> dict[str, dict]:
    """`scenario_key` -> the LIVE playbook document, for the scenarios in the pool (#17).

    READ IN THE SAME CONNECTION WINDOW AS THE POOL, and for the same reason: the service
    holds no database handle while answering, so a playbook cannot be fetched per request.
    That is why `responding.respond` takes a `playbook_for` function rather than looking one
    up itself -- the same shape as `moves_for` and `label_for`.

    `status='live'` is `storage.get_playbook_for_scenario`'s default and is the guard that
    matters: the placebo twins and the UNRESOLVED r1 trial documents sit in this same table
    and are indistinguishable from production content without it. Serving a placebo to a CSM
    is exactly what that filter prevents, so this calls the function rather than writing its
    own SELECT.

    A scenario with no live playbook is simply absent, and the procedure path falls back to
    the Layer B answer for it -- the ordinary case for contract_and_legal_review, 1 of 34.
    """
    playbooks: dict[str, dict] = {}
    missing = []
    for key in sorted({p["scenario_key"] for p in pairs}):
        row = storage.get_playbook_for_scenario(conn, key)
        if (row or {}).get("playbook"):
            # THE WHOLE ROW, not just row["playbook"]. `n_evidence` is a sibling of the
            # document rather than a field inside it, and `play_confidence` (issue #18) is
            # exactly the question "how much evidence does this play rest on" -- storing only
            # the document silently drops the one number that intent exists to report.
            playbooks[key] = row
        else:
            missing.append(key)
    print(f"[playbook] {len(playbooks)} scenarios have a live playbook, {len(missing)} do "
          f"not and will answer from Layer B instead", flush=True)
    if missing:
        print(f"[playbook] no live playbook: {', '.join(missing)}", flush=True)
    return playbooks


async def _build_store(config, pairs: list[dict], scenario_keys: list[str],
                       index_name: str = VECTOR_INDEX_NAME, store_kind: str = VECTOR_STORE):
    """The store the pool ranks with: `store_kind`, which the Brain database decides
    (`_vector_store_for`), or the VECTOR_STORE constant's "memory" rollback.

    THE ROLLBACK PATH IS THE ONE PLACE IN THIS PROCESS THE SYNCHRONOUS GATEWAY CLIENT IS
    STILL USED. It embeds the pool HERE, at startup, before anything is served and before
    the async client makes a single call -- and it is also the path that still WANTS the
    embed cache, because 6,496 triggers is exactly the corpus-sized work the cache exists
    for.

    That is permitted by the SEQUENTIAL-use carve-out in Brain/docs/GOTCHAS.md, which is
    where the rule and its one residual hazard live: the two limiters do not share a rate
    WINDOW, so on a cold-cache rollback start the first CSM questions can land in the same
    window as the tail of those startup embeddings. Read that entry before relying on this.
    """
    if store_kind == "memory":
        print(f"[vectors] ROLLBACK PATH: embedding {len(pairs)} triggers in-process "
              f"(warm gateway cache -> mostly free)...", flush=True)
        vectors = embedder.embed_query_matrix([p["trigger_text"] for p in pairs])
        return vector_store.InMemoryTriggerStore([p["pair_id"] for p in pairs], vectors)
    if store_kind == "pgvector":
        store = await vector_store.PgVectorTriggerStore.open(
            config.database_url, scenario_keys=scenario_keys)
        where = f"pgvector at {redacted(config.database_url)}"
        print(f"[vectors] {where}, restricted to {len(scenario_keys)} coachable scenarios "
              f"-- exact search, nothing embedded, no vectors held", flush=True)
        # EVERY pair, not a sample: absence is one anti-join in the database, not a network
        # round trip per id as on Pinecone.
        sample_size = len(pairs)
    elif store_kind == "pinecone":
        if not config.pinecone_api_key:
            raise SystemExit("ERROR: this Brain database searches Pinecone, and "
                             "PINECONE_API_KEY is not set.")
        store = await vector_store.PineconeTriggerStore.open(
            config.pinecone_api_key, index_name, scenario_keys=scenario_keys)
        where = index_name
        print(f"[vectors] {index_name}, restricted to {len(scenario_keys)} coachable "
              f"scenarios -- nothing embedded, no vectors held", flush=True)
        sample_size = COVERAGE_SAMPLE
    else:
        raise SystemExit(f"ERROR: unknown vector store {store_kind!r} -- expected "
                         f"'pinecone', 'pgvector' or 'memory'.")
    try:
        await _assert_store_covers_pool(store, pairs, where, sample_size)
    except BaseException:
        # Closed HERE, by the function that opened it. The guard exits the process on a
        # fatal coverage gap, so `_build_store` never returns and `_run`'s `finally` has no
        # pool to close -- the operator would get "Unclosed client session" noise stacked on
        # top of the multi-line coverage error the guard exists to make readable.
        # BaseException, not Exception: SystemExit is the case that actually happens.
        await store.aclose()
        raise
    return store


async def _assert_store_covers_pool(store, pairs: list[dict],
                                    index_name: str = VECTOR_INDEX_NAME,
                                    sample_size: int = COVERAGE_SAMPLE) -> None:
    """Refuse to serve if the index is missing pool pairs. See ADR 0008.

    The failure this prevents is silent, which is why it is worth a second of startup: a
    pipeline run that writes kb_pairs to Postgres before upserting their trigger vectors
    leaves those pairs in the pool and absent from the ranking, so they can NEVER be
    retrieved. Nothing errors, no log line appears, and a CSM simply never sees those
    exchanges -- it would surface as an unexplained quality complaint months later.

    Sampled rather than exhaustive, and the sample is random per start so repeated restarts
    widen the coverage actually checked. The full check is ops/check_vector_coverage.py, to
    be run after shipping a layer.
    """
    sample = random.sample(pairs, min(sample_size, len(pairs)))
    fatal, stale = await store.unretrievable(sample)
    if stale:
        print(f"[vectors] WARNING: {len(stale)} of {len(sample)} sampled pairs are filed "
              f"under a different scenario_key in the index than in Postgres, but remain "
              f"searchable (e.g. {stale[0][0]}: {stale[0][1]}). Re-ship the trigger vectors "
              f"to resync.", flush=True)
    if fatal:
        detail = "; ".join(f"{pair_id} ({reason})" for pair_id, reason in fatal[:3])
        raise SystemExit(
            f"ERROR: {len(fatal)} of {len(sample)} sampled coachable kb_pairs CANNOT be "
            f"retrieved from {index_name} -- {detail}. Those exchanges would be "
            f"invisible to every situation, so this refuses to serve rather than degrade "
            f"silently. Re-ship the trigger vectors (ops/ship_layer_b.py --vectors "
            f"triggers), then verify with ops/check_vector_coverage.py.")
    print(f"[vectors] coverage guard: {len(sample)}/{len(sample)} sampled pairs present "
          f"and admitted by the scenario filter", flush=True)


def _load_key_moves(conn, pairs: list[dict]) -> dict[str, list]:
    """`scenario_key` -> live playbook `key_moves`, for the scenarios in the pool.

    Reads through storage.get_playbook_for_scenario, whose status='live' default is the
    guard that matters: the placebo twins and the UNRESOLVED r1 trial documents share this
    table and are indistinguishable from production content without it. A scenario with no
    live playbook is simply absent, and answering degrades to pairs-only for it -- which is
    the ordinary case for contract_and_legal_review, the 1 of 34 coachable scenarios whose
    playbook snap collapsed below the move floor.
    """
    moves: dict[str, list] = {}
    missing = []
    for key in sorted({p["scenario_key"] for p in pairs}):
        playbook = storage.get_playbook_for_scenario(conn, key)
        found = (playbook or {}).get("playbook", {}).get("key_moves")
        if found:
            moves[key] = found
        else:
            missing.append(key)
    print(f"[playbook] AUGMENTED PROMPT IS ON -- {len(moves)} scenarios have live key "
          f"moves, {len(missing)} do not and will use the pairs-only prompt", flush=True)
    if missing:
        print(f"[playbook] no live playbook: {', '.join(missing)}", flush=True)
    return moves


def _load_docs(conn):
    """The product-docs index (ADR 0020), loaded once at startup, on the startup connection,
    and read-only. A missing or empty store is a startup failure, not a silent docs-off:
    PRODUCT_DOCS was turned on deliberately.

    WHERE FROM (2026-12-18): CORTEX_CHUNKS_DB names a SQLite store and always wins. Otherwise a
    Brain database that has `cortex_chunks` (RDS after migration 0004) is read -- production --
    and one without it (Neon, a laptop) falls back to the SQLite store ops/chunk_cortex.py
    builds. Either way the index is searched in memory; no question touches the database."""
    import os
    from shared import cortex_search
    named = os.environ.get("CORTEX_CHUNKS_DB")
    if not named and conn.execute("SELECT to_regclass('cortex_chunks')").fetchone()[0] is not None:
        index, source = cortex_search.CortexIndex.load_postgres(conn), "brain.cortex_chunks"
    else:
        source = named or str(cortex_search.DEFAULT_DB)
        index = cortex_search.CortexIndex.load(source)
    print(f"product docs: {len(index)} chunks from {source}", file=sys.stderr)
    return index


def build_label_resolver():
    """The two filename resolvers, sharing ONE account index read once at startup.

    `label_for` answers "what should this citation read as" and always returns something.
    `account_for` answers "which client was this" and returns None where the recorded data
    does not say -- issue #22 needs that distinction, because its whole output is a list of
    client names and a wrong one is worse than an opaque one.

    ONE INDEX, TWO READERS. Building it twice would read the sidecar directories twice for
    an identical result, and would let the two functions disagree about a call if the
    directories changed between them.
    """
    root = Path(__file__).resolve().parent.parent
    # Only folders named by an expert key ("prateek"); working folders beside them
    # ("prateek_pull", "prateek_excluded_hiring") hold calls that are not in the Brain.
    expert_dirs = sorted(p for p in (root / EXPERT_SIDECAR_ROOT).glob("*")
                         if p.is_dir() and p.name.isalpha() and p.name.islower())
    # Naren's folders first: a call both he and an expert were on keeps his reading.
    index = citations.build_account_index([*(root / d for d in SIDECAR_DIRS), *expert_dirs])
    narens = {s.name[: -len(".speakers.json")] + ".txt"
              for d in SIDECAR_DIRS for s in (root / d).glob("*.speakers.json")}
    expert_calls = {s.name[: -len(".speakers.json")] + ".txt"
                    for d in expert_dirs for s in d.glob("*.speakers.json")} - narens
    if index:
        print(f"[citations] {len(index)} UUID-named calls resolved to an account from "
              f"recorded participants", flush=True)
    else:
        # Criterion 3 of issue #22, and the state of any machine without the (gitignored,
        # machine-local) recordings directories: every UUID call cites its raw filename and
        # names no account. Thinner, not broken.
        print("[citations] no participant sidecars found -- UUID-named calls will cite "
              "their raw filename and name no account", flush=True)
    return (lambda filename: citations.resolve_label(
                filename, index, account_first=(filename or "").strip() in expert_calls),
            lambda filename: citations.account_for(filename, index))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default=api.DEFAULT_HOST)
    ap.add_argument("--port", type=int, default=api.DEFAULT_PORT)
    ap.add_argument("--ask", help="answer one situation, print JSON, exit")
    ap.add_argument("--hostaddr", default=DEFAULT_HOSTADDR,
                    help="IP for the Neon host; the system resolver refuses *.neon.tech. "
                         "Pass '' to disable.")
    args = ap.parse_args()

    # *** ONE EVENT LOOP FOR THE WHOLE PROCESS, and it is not a style choice. ***
    #
    # `shared/gateway.py`'s admission gate is keyed on the running loop, because an asyncio
    # primitive raises if awaited from a loop other than the one it bound to. A process that
    # wrapped each request in its own `asyncio.run` would therefore get a FRESH limiter and
    # semaphore every time -- so the per-API-key bound would silently become per-request,
    # i.e. unbounded, and look perfectly healthy until the gateway started rejecting.
    #
    # ONE `asyncio.run` around the whole of main is what guarantees that, and issue #31 is
    # what made it possible: with an ASGI server, uvicorn runs INSIDE our loop instead of
    # blocking it, so there is no longer a blocking `serve_forever` to work around and no
    # `run_until_complete`-per-request bridge to maintain. That bridge existed for exactly
    # one ticket and is now deleted.
    try:
        return asyncio.run(_run(args))
    except KeyboardInterrupt:
        # Uvicorn re-raises SIGINT after its graceful shutdown has completed, so by here the
        # server has stopped and `on_shutdown` has closed everything. Reporting that as a
        # traceback and exit 130 would make an ordinary Ctrl-C look like a crash to whatever
        # supervises this process. The stdlib server used to catch this itself.
        return 0


def _embed_query(gateway):
    """The request path's embedder: straight to the async gateway, past `preprocessing`.

    *** THIS IS WHAT REMOVES THE BLOCKER ADR 0003 WAS BUILT AROUND, and not the way that
    ADR predicted. *** It named the embed cache's thread affinity as the thing to fix --
    `shared/embed_cache.py` opens SQLite without `check_same_thread=False`, so a second
    request thread touching that connection raises outright.

    It does not need fixing, because on this path it does not need to EXIST. Routing around
    `preprocessing/embedder.py` means `_cache_for_backend()` is never called, so the
    connection that raises is never created -- there is no thread-bound object in the
    request path at all. Nothing in `shared/` is edited and Brain's pipeline is untouched.

    And nothing is lost by skipping the cache: a live CSM situation is a NOVEL STRING and
    therefore a guaranteed miss. The cache would pay a SQLite write for a hit that never
    comes. It stays enabled everywhere it earns its keep -- the pipeline, and this file's
    own `memory` rollback path, which embeds 6,496 triggers at startup.

    Returns a numpy matrix because that is what every caller of `embed_query` already
    expects, so this substitution is invisible above it.
    """
    # Model and width come from tuning.yaml, exactly as preprocessing/embedder does, rather
    # than from shared.gateway's defaults. They agree today. They must not be ALLOWED to
    # disagree: a change to `embedding.gemini_model` re-embeds the corpus and re-ships
    # Pinecone, and a request path still querying with the old model would compare vectors
    # across two embedding spaces at the same width -- which Brain/CLAUDE.md calls the
    # biggest live hazard in this project, and which raises no error at all.
    cfg = get_tuning().embedding
    model = cfg.gemini_model or EMBED_MODEL
    dimensions = cfg.gemini_dimensions or EMBED_DIMENSIONS

    async def embed(texts: list[str]):
        return np.asarray(
            await gateway.embed(list(texts), model=model, dimensions=dimensions),
            dtype=np.float32)
    return embed


async def _run(args) -> int:
    # `pool` and `gateway` are bound before the try so the finally can close whatever got
    # as far as existing -- a failure part-way through startup must not leave an open
    # Pinecone session for `loop.close()` to tear down underneath. The coverage guard's own
    # exit is handled where the store is opened, in `_build_store`, because on that path
    # `build_pool` never returns and there is no pool here to close.
    pool = gateway = None
    closed = False

    async def _close() -> None:
        """Release the gateway client and the pool's store. Safe to call twice.

        Called from the server's lifespan shutdown AND from the `finally` below, because
        neither covers every exit on its own -- see the note at the `serve` call. Closing an
        httpx client twice is harmless, but the Pinecone session is not, hence the flag.
        """
        nonlocal closed
        if closed:
            return
        closed = True
        # An unclosed AsyncClient leaks its connection pool and warns on exit. The pool
        # closes its own store -- see RetrievalPool.aclose.
        if gateway is not None:
            await gateway.aclose()
        if pool is not None:
            await pool.aclose()

    try:
        (pool, moves_by_scenario, playbooks_by_scenario, coachable_scenarios,
         following_by_pair, verify, docs) = await build_pool(args.hostaddr or None)
        label_for, account_for = build_label_resolver()
        # None unless the constant above was edited. answer_situation treats None as
        # pairs-only, so the shipped path never touches the playbook code at all.
        moves_for = moves_by_scenario.get if PLAYBOOK_AUGMENTED else None

        gateway = AsyncGatewayClient()
        embed_query = _embed_query(gateway)

        async def answer(situation: str, thread=()) -> dict:
            # Through responding.respond, not answer_situation directly (issue #14): intake
            # runs first and decides whether this is answerable as written, needs the
            # client's actual words, or is out of scope. answer_situation is unchanged and
            # is what the reply_to_client path calls.
            #
            # `thread` is the conversation the caller replayed (issue #15). Nothing is
            # stored here between requests, which is the point -- see the module docstring.
            return await responding.respond(
                situation, pool, gateway, embed_query=embed_query,
                thread=thread, label_for=label_for, moves_for=moves_for,
                playbook_for=playbooks_by_scenario.get,
                scenarios_for=lambda: coachable_scenarios,
                following_for=lambda pair_id: following_by_pair.get(pair_id, []),
                account_for=account_for,
                search_from_conversation=SEARCH_FROM_CONVERSATION,
                answer_sees_conversation=ANSWER_SEES_CONVERSATION,
                wide_retry=WIDE_RETRY, k=ANSWER_SHORTLIST_K,
                time_left=admission.seconds_left, compose=COMPOSE, docs=docs)

        if args.ask:
            # One message, no thread. `--ask` is a single-shot check of the whole path.
            print(json.dumps(await answer(args.ask, ()), indent=2))
            return 0

        # `ready` is trivially true by the time we get here -- the pool is loaded and the
        # coverage guard has passed, or this line was never reached. It is wired anyway
        # because the endpoint's value is in a state the process can report WHILE
        # listening, which is what issue #32's queue bound will need; leaving it
        # unconnected now would mean discovering the seam does not reach the answerer then.
        #
        # `on_shutdown` IS HOW THE TEARDOWN ACTUALLY RUNS ON Ctrl-C, and the `finally` below
        # is not enough on its own. Measured: `asyncio.run` installs a SIGINT handler that
        # cancels this task, uvicorn re-raises the signal into it, and by the time the
        # `finally` runs the task is already cancelled -- so its first `await ...aclose()`
        # raises CancelledError and the client and Pinecone session leak. Uvicorn runs the
        # lifespan shutdown as part of its GRACEFUL stop, before any of that. The `finally`
        # still matters for every other exit: `--ask`, a startup failure, a bind failure.
        # POST /admin/setup: ON only while ASK_NAREN_SETUP_TOKEN is set (ask_naren/db/admin_setup.py),
        # to fill a database only the deployment can reach. Remove the setting after cutover.
        from ask_naren.db.admin_setup import SetupJobs
        await api.serve(answer, host=args.host, port=args.port, ready=lambda: True,
                        on_shutdown=_close, verify=verify, setup=SetupJobs.from_env(),
                        experts=experts.roster(pool.pairs), docs_loaded=docs is not None)
    finally:
        # Covers `--ask`, a startup failure and a bind failure. On Ctrl-C the lifespan
        # shutdown has already run `_close`, and this task is cancelled by then -- which is
        # exactly why the teardown does not live here alone.
        await _close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
