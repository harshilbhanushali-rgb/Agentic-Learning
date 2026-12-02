"""Where Ask Naren's nearest-neighbour search actually runs (ADR 0008).

Every vector operation is behind ONE method -- `search(query_vec, top_k)` returning
`(pair_id, cosine)` nearest first. A third implementation, `PgVectorTriggerStore`, searches
Postgres (pgvector) on AWS RDS; it is used when the Brain database names it, and is
described at the class. The original two:

  * `PineconeTriggerStore` is what ships. The vectors already exist in the pipeline's
    `narens-brain-3072` index and the stored values are exact (cos = 1.000000 on 24/24
    pairs). The process holds NO VECTORS at all -- 79.8 MB -> 0, measured -- and never
    embeds the corpus. Startup time itself is dominated by the Postgres read either way and
    is NOT the win on a machine whose local embed cache is warm; see ADR 0008's corrected
    startup section before quoting a speedup.

    ITS SEARCH IS APPROXIMATE, THOUGH, AND THAT IS NOT A BUG TO FIX. Querying the index
    with one of its own stored unit vectors scores that record between 0.999321 and
    1.00135 -- above 1 is not a cosine, so the scores come from a quantized ANN
    representation. Measured over 47 real situations: same top-ranked kb_pair 47/47,
    cosine |delta| max 1.62e-3, and 3/47 situations whose rank-1 margin is NARROWER than
    that error, i.e. where the approximation could pick the other exchange. Accepted
    because ADR 0005 measured that cosine does not separate right answers from wrong ones,
    so choosing between two exchanges 1e-3 apart is not a quality-relevant decision. Full
    numbers in ask-naren/audit/equivalence_vector_store.py.

  * `InMemoryTriggerStore` is the numpy path Ask Naren shipped with. It is not legacy
    baggage: it is what lets the whole test suite run with no network, and it is what
    `ops/serve_ask_naren.py`'s rollback constant switches back to in one line.

BOTH return BARE string identifiers, deliberately. Pinecone keys its records
`trigger_<pair_id>` while Postgres yields an integer `pair_id`; if the two stores disagreed
about that shape, a rollback would swap in a store the pool cannot post-filter, and the
symptom would be Ask Naren declining every situation -- which reads as a quality problem
rather than a type bug. One contract, asserted in tests on both implementations.

WHAT THIS MODULE DOES NOT DO: it does not decide which pairs are answerable. A ranking is
just a ranking; `RetrievalPool` post-filters it, because neither of the two correctness
gates -- content dedup and the coachable restriction -- is fully expressible in a metadata
filter. See retrieval.py.
"""
from __future__ import annotations

from typing import Protocol, Sequence

import numpy as np

# The namespace Layer B's ship populates with trigger vectors, and the one
# shared/pinecone_store.query_triggers already reads. Response vectors live in a sibling
# namespace and are not what a situation is matched against.
TRIGGERS_NAMESPACE = "triggers"

# Pinecone's record id for a trigger vector, as ops/ship_layer_b.py writes it.
_ID_PREFIX = "trigger_"


class TriggerVectorStore(Protocol):
    """The one seam this design has (ADR 0008).

    `search` returns at most `top_k` `(pair_id, cosine)` tuples, NEAREST FIRST, where
    `pair_id` is the bare identifier as a string. Ordering is the store's and is not
    recomputed by the caller -- two ranking implementations would be a place for the
    shortlist and the shipped rank-1 path to disagree silently about what "closest" means.

    AWAITED SINCE ISSUE #30, on BOTH implementations. The Pinecone store genuinely waits on
    a network; the in-memory one is a numpy dot product with nothing to await. It is still
    `async def`, because a Protocol with two different calling conventions is not one seam
    -- and one seam is the whole property this module exists to provide, the thing that lets
    `ops/serve_ask_naren.py` swap the store back in a single line. An `await` on a coroutine
    that never suspends costs one trip through the event loop and buys that.
    """

    async def search(self, query_vec, top_k: int,
                     scenario_keys: Sequence[str] | None = None) -> list[tuple[str, float]]:
        """`scenario_keys`, when given, NARROWS the store's own coachable filter for this one
        search (whom the CSM chose to consult); it can never widen it."""
        ...


def _narrowed(allowed: Sequence[str], requested: Sequence[str] | None) -> list[str]:
    """The store's coachable keys, narrowed to `requested` when given -- never widened."""
    if requested is None:
        return list(allowed)
    return sorted(set(allowed) & set(requested))


class InMemoryTriggerStore:
    """The pre-ADR-0008 numpy search, kept for tests and for rollback.

    Holds the pool's own identifiers, so every ranking it returns is authorised by
    construction and the pool's post-filter is a no-op over it. That is what makes the two
    stores substitutable rather than merely similar.
    """

    def __init__(self, pair_ids: Sequence, vectors: np.ndarray):
        vectors = np.asarray(vectors, dtype=np.float32)
        if len(pair_ids) != len(vectors):
            raise ValueError(
                f"{len(pair_ids)} pair_ids but {len(vectors)} vectors -- a store whose rows "
                f"and vectors disagree would answer from the wrong kb_pair silently")
        self.pair_ids = [str(p) for p in pair_ids]
        self.vectors = _unit_rows(vectors)

    #: Holds pair ids only, so it cannot narrow by topic; the pool asks it for the whole
    #: ranking instead and filters (retrieval.RetrievalPool.topk).
    FILTERS_BY_SCENARIO = False

    async def search(self, query_vec, top_k: int,
                     scenario_keys: Sequence[str] | None = None) -> list[tuple[str, float]]:
        """`async def` with nothing awaited inside it, deliberately -- see the Protocol.

        The work here is a 6,496 x 3072 dot product, which is CPU and measured in single
        milliseconds. It is NOT moved to a thread: doing so would put a thread back into the
        request path that issue #27 exists to keep free of them, to hide a few milliseconds.
        """
        if not self.pair_ids:
            return []
        # Both sides unit-normalized, so the returned numbers ARE cosines. Normalizing the
        # query cannot change the ranking (a positive scalar does not reorder a sort) but it
        # is what makes the reported figures mean what a caller reads them as.
        q = _unit_rows(np.asarray([query_vec], dtype=np.float32))[0]
        sims = self.vectors @ q
        order = np.argsort(-sims)[:top_k]
        return [(self.pair_ids[int(i)], float(sims[int(i)])) for i in order]


class PineconeTriggerStore:
    """The shipped store: the pipeline's `narens-brain-3072` index, read-only.

    `scenario_keys` is the coachable restriction, expressed as a metadata filter. The
    retrieval module's docstring used to say this restriction "cannot be expressed there at
    all" because `is_coachable` is not in Pinecone's metadata. True of that field, and the
    conclusion does not follow: coachability is a property of a SCENARIO and `scenario_key`
    IS in the metadata. Measured free -- 218ms filtered against 221ms unfiltered.

    The keys are passed IN rather than derived here, because they come from
    shared.relative_match.is_sink_flags -- Brain's one definition of "sink" -- read from
    Postgres at startup. Deriving them here would write a second definition into a metadata
    filter, which is the specific latent bug retrieval.coachable_scenario_keys warns about.

    Holds no database handle and cannot write: this class only ever queries.
    """

    def __init__(self, index, *, scenario_keys: Sequence[str],
                 namespace: str = TRIGGERS_NAMESPACE):
        """`index` is a `shared.pinecone_store.AsyncTriggerIndex`, HELD OPEN.

        It used to be an api_key and an index name, with the connection re-derived inside
        every `search`. That was affordable when the process answered one CSM at a time;
        under issue #27 it would resolve the index host on every question. Use `open()`
        rather than constructing this directly -- the bare constructor exists so a test can
        pass a fake index without a network.

        KEYWORD-ONLY AFTER `index`, and that is a FIX rather than a preference. The old
        signature was `(api_key, index_name, scenario_keys)`. When it changed, an
        unconverted caller in ask-naren/audit/ silently bound `index=api_key` and
        `scenario_keys="narens-brain-3072"` -- and `if not scenario_keys` passes on a
        non-empty string, so `sorted(set(...))` built a scenario filter over single
        CHARACTERS. The guard below, whose whole purpose is to refuse an unrestricted
        filter, was defeated by a positional reshuffle with no error at all. Keywords
        make that class of miss impossible.
        """
        if not scenario_keys:
            raise ValueError(
                "no coachable scenario keys -- an unrestricted filter would let Ask Naren "
                "answer from scenarios it is not allowed to coach")
        self._index = index
        self._namespace = namespace
        self._scenario_keys = sorted(set(scenario_keys))

    @classmethod
    async def open(cls, api_key: str, index_name: str, *, scenario_keys: Sequence[str],
                   namespace: str = TRIGGERS_NAMESPACE) -> "PineconeTriggerStore":
        """Resolve and hold the index once, at startup."""
        from shared import pinecone_store
        # Validated BEFORE the connection is opened, so a misconfigured pool fails without
        # a network round trip and without a handle to close.
        if not scenario_keys:
            raise ValueError(
                "no coachable scenario keys -- an unrestricted filter would let Ask Naren "
                "answer from scenarios it is not allowed to coach")
        index = await pinecone_store.AsyncTriggerIndex.open(api_key, index_name)
        return cls(index, scenario_keys=scenario_keys, namespace=namespace)

    async def aclose(self) -> None:
        await self._index.aclose()

    FILTERS_BY_SCENARIO = True

    async def search(self, query_vec, top_k: int,
                     scenario_keys: Sequence[str] | None = None) -> list[tuple[str, float]]:
        """The ranking, translated into this module's contract.

        `_bare_id` and `_clamp_cosine` are applied HERE and are not the transport's job.
        Pinecone answers with its own record ids (`trigger_1234`) and with scores that can
        read 1.00135, which is not a cosine at all. Both conversions belong to the STORE
        because both stores must agree on one contract -- putting them a layer down would
        give the two implementations different outputs and turn a rollback into a silent
        change of meaning. See `shared/pinecone_store.AsyncTriggerIndex` for the same note
        from the other side.
        """
        keys = _narrowed(self._scenario_keys, scenario_keys)
        if not keys:            # an empty `$in` is not a filter Pinecone accepts
            return []
        matches = await self._index.query_trigger_vectors(
            _as_floats(query_vec), top_k=top_k,
            namespace=self._namespace, scenario_keys=keys)
        return [(_bare_id(m_id), _clamp_cosine(score)) for m_id, score in matches]

    async def unretrievable(self, pairs: Sequence[dict]) -> tuple[list[tuple[str, str]],
                                                                  list[tuple[str, str]]]:
        """(fatal, stale) for these pool pairs -- the startup guard (ADR 0008).

        Retrieval depends on the index holding a trigger vector for every coachable pair,
        AND on that vector being admitted by the search's `scenario_key` filter. A pool pair
        failing either test is PERMANENTLY UNRETRIEVABLE: nothing errors, nothing logs, and a
        CSM simply never sees those exchanges. That is the worst failure shape available
        here, which is why it is worth a couple of seconds at every start.

        TWO FAILURE MODES, and an audit found that checking only the first is not enough:

          * `absent`    -- no record for that pair_id. The obvious case: a pipeline run
                           wrote kb_pairs to Postgres before upserting their vectors.
          * `key drift` -- the record exists, but the `scenario_key` in its metadata is NOT
                           one the filter admits, so the search can never return it. The
                           pool's key is read LIVE from Postgres while the index's was
                           written at vector-ship time, and `response_taxonomy_auto_pass.py`
                           and `calibration/graduate_sink_topics.py` both UPDATE
                           `kb_pairs.scenario_key` with NO re-upsert -- graduating a sink
                           into a coachable scenario, which is exactly the case
                           `retrieval.coachable_scenario_keys` warns moves between runs.
                           A presence-only guard reports full coverage while every pair in
                           the graduated scenario is invisible. Measured 0 drifted of 6,496
                           on 2026-09-08, so this is latent today, not live.

        Returns them separately because they are not equally serious. `fatal` cannot be
        retrieved at all. `stale` is a record whose key differs from Postgres but is still
        inside the filter, so it IS retrievable -- the pool decides the scenario an answer
        reports anyway. Worth surfacing, not worth refusing to serve over.

        Absence is confirmed with an exact `fetch` before being called fatal, because the
        cheap check is an ANN query and a false alarm must not refuse a healthy index. A key
        that came BACK needs no confirmation -- the metadata is the authority on itself.
        """
        expected = {str(p["pair_id"]): p["scenario_key"] for p in pairs}
        indexed = await self._index.present_trigger_pair_ids(
            list(expected), namespace=self._namespace)

        admitted = set(self._scenario_keys)
        fatal: list[tuple[str, str]] = []
        stale: list[tuple[str, str]] = []
        for pair_id, index_key in indexed.items():
            if index_key == expected[pair_id]:
                continue
            if index_key in admitted:
                stale.append((pair_id, f"index has {index_key!r}, pool has "
                                       f"{expected[pair_id]!r} -- still searchable"))
            else:
                fatal.append((pair_id, f"scenario_key drift: index has {index_key!r}, "
                                       f"which the filter does not admit; pool has "
                                       f"{expected[pair_id]!r}"))

        provisional = [p for p in expected if p not in indexed]
        if provisional:
            confirmed = await self._index.fetch_trigger_ids(
                [f"{_ID_PREFIX}{p}" for p in provisional], namespace=self._namespace)
            found = {_bare_id(i) for i in confirmed}
            fatal.extend((p, "absent from the index") for p in provisional if p not in found)
        return fatal, stale


class PgVectorTriggerStore:
    """The trigger vectors in Postgres (pgvector), on the same database as the Brain tables.

    Replaces `PineconeTriggerStore` when the Brain database says so (`brain_meta`
    `vector_store = pgvector`, written by ops/copy_brain_to_rds.py). Same contract: bare
    string ids, nearest first, cosines kept inside [-1, 1].

    WHAT IS DIFFERENT, AND WHY IT IS BETTER HERE:

      * EXACT. There is no ANN index (0002_trigger_vectors.sql explains why), so the ranking
        is the true cosine order. Pinecone's was approximate, with a measured 1.6e-3 error.

      * NO KEY DRIFT. The scenario filter JOINS `kb_pairs` and reads its LIVE
        `scenario_key`, rather than a copy written into vector metadata at ship time. The
        "key drift" failure `PineconeTriggerStore.unretrievable` has to hunt for cannot
        happen, so `stale` is always empty and only absence is checked.

      * IT HOLDS A DATABASE CONNECTION WHILE SERVING. The Pinecone path closed Postgres
        before the first request; a search in Postgres cannot. What keeps "Ask Naren cannot
        write to Brain" true is now the ROLE: ask_naren_service can SELECT six tables, and
        every session is read-only (0003_service_role.sql, and again on each connection
        below). That is a permission, not a convention.

    `search_path` decides which schema's `trigger_vectors` and `kb_pairs` are read -- `brain`
    in production, a scratch schema in the integration tests.
    """

    DEFAULT_SEARCH_PATH = "brain,extensions"

    def __init__(self, pool, *, scenario_keys: Sequence[str], generation: str | None = None):
        """`pool` is a `psycopg_pool.AsyncConnectionPool`, already open. Use `open()`.

        `generation` is the Brain's `brain_meta.copied_at` when this process loaded it. See
        `search`: a different value later means the Brain was replaced underneath us.
        """
        if not scenario_keys:
            raise ValueError(
                "no coachable scenario keys -- an unrestricted filter would let Ask Naren "
                "answer from scenarios it is not allowed to coach")
        self._pool = pool
        self._scenario_keys = sorted(set(scenario_keys))
        self._generation = generation

    @classmethod
    async def open(cls, database_url: str, *, scenario_keys: Sequence[str],
                   search_path: str = DEFAULT_SEARCH_PATH,
                   max_connections: int = 4) -> "PgVectorTriggerStore":
        """Open and hold a small pool of read-only connections, at startup.

        FOUR CONNECTIONS. Six answers run at once (ADR 0010) and each runs one to four
        searches, but a search is milliseconds of a connection's time against seconds of
        model calls around it, so a queue for a connection is rare and short. The role's
        own `connection limit 10` is the ceiling.
        """
        if not scenario_keys:
            raise ValueError(
                "no coachable scenario keys -- an unrestricted filter would let Ask Naren "
                "answer from scenarios it is not allowed to coach")
        from psycopg_pool import AsyncConnectionPool

        from ask_naren.db import connection_url

        pool = AsyncConnectionPool(
            connection_url(database_url), min_size=1, max_size=max_connections, open=False,
            # CHECKED ON CHECKOUT, AND KEPT ALIVE. psycopg_pool's default is no check, so after
            # an RDS restart or failover every idle connection was handed out dead and its
            # CSM got an error (bug hunt, 2026-11-23). The check is one round trip per
            # search; keepalives stop a silent network drop from hanging until the deadline.
            check=AsyncConnectionPool.check_connection,
            # Set per connection as well as on the role, so a store opened with a broader
            # login (the master user, in a verification run) is still read-only.
            kwargs={"autocommit": True,
                    "keepalives": 1, "keepalives_idle": 30, "keepalives_interval": 10,
                    "keepalives_count": 5,
                    "options": f"-c search_path={search_path} "
                               f"-c default_transaction_read_only=on"})
        await pool.open(wait=True, timeout=30)
        try:
            async with pool.connection() as conn:
                generation = await _generation(conn)
        except BaseException:
            await pool.close()
            raise
        return cls(pool, scenario_keys=scenario_keys, generation=generation)

    async def aclose(self) -> None:
        await self._pool.close()

    FILTERS_BY_SCENARIO = True

    async def search(self, query_vec, top_k: int,
                     scenario_keys: Sequence[str] | None = None) -> list[tuple[str, float]]:
        """Exact cosine ranking over the coachable scenarios, nearest first.

        `<=>` is pgvector's cosine DISTANCE, so 1 - distance is the cosine itself; the query
        need not be unit length for that to hold.
        """
        keys = _narrowed(self._scenario_keys, scenario_keys)
        if not keys:
            return []
        async with self._pool.connection() as conn:
            rows = await (await conn.execute(
                """with q as (select %s::vector as v)
                   select t.pair_id::text, 1 - (t.embedding <=> q.v)
                   from trigger_vectors t
                   join kb_pairs k on k.pair_id = t.pair_id
                   cross join q
                   where k.scenario_key = any(%s)
                   order by t.embedding <=> q.v
                   limit %s""",
                (_vector_literal(query_vec), keys, int(top_k)))).fetchall()
            # THE BRAIN MUST STILL BE THE ONE THIS PROCESS LOADED. The pool's texts were read
            # once at startup and are keyed by pair_id, while this search reads the tables
            # live; a Brain copied in with --replace reuses the ids for different exchanges,
            # so every answer would quote an unrelated exchange as Naren's -- silently (bug
            # hunt, 2026-11-23). Checked in the same connection, after the search: a mismatch
            # is a loud error (service_error to the CSM) until the process is restarted.
            # One indexed lookup; skipped when the Brain had no copied_at at startup.
            if self._generation is not None and (await (await conn.execute(
                    "select value from brain_meta where key = 'copied_at'")).fetchone()
                    or (None,))[0] != self._generation:
                raise RuntimeError(
                    "the Brain database was replaced after this process loaded it "
                    "(brain_meta.copied_at changed) -- restart the service")
        return [(pair_id, _clamp_cosine(cos)) for pair_id, cos in rows]

    async def unretrievable(self, pairs: Sequence[dict]) -> tuple[list[tuple[str, str]],
                                                                  list[tuple[str, str]]]:
        """(fatal, stale) -- the same startup guard as Pinecone's. `stale` is always empty:
        the filter reads kb_pairs' live key, so a key cannot drift (see the class note)."""
        ids = [int(p["pair_id"]) for p in pairs]
        async with self._pool.connection() as conn:
            rows = await (await conn.execute(
                """select p.pair_id::text
                   from unnest(%s::int[]) as p(pair_id)
                   left join trigger_vectors t on t.pair_id = p.pair_id
                   where t.pair_id is null""", (ids,))).fetchall()
        return [(r[0], "no vector in trigger_vectors") for r in rows], []

    async def stored_vectors(self, pair_ids: Sequence) -> dict[str, list[float]]:
        """The stored vectors for these pairs, for GET /verify's self-match check."""
        async with self._pool.connection() as conn:
            rows = await (await conn.execute(
                "select pair_id::text, embedding::text from trigger_vectors "
                "where pair_id = any(%s)", ([int(p) for p in pair_ids],))).fetchall()
        return {pair_id: [float(x) for x in text.strip("[]").split(",")]
                for pair_id, text in rows}

    async def fetch(self, sql: str, params: tuple = ()) -> list[tuple]:
        """One read-only query on the store's pool -- for GET /verify's reports."""
        async with self._pool.connection() as conn:
            return await (await conn.execute(sql, params)).fetchall()


async def _generation(conn) -> str | None:
    """`brain_meta.copied_at` -- which copy of the Brain this is -- or None without one."""
    if (await (await conn.execute("select to_regclass('brain_meta')")).fetchone())[0] is None:
        return None
    row = await (await conn.execute(
        "select value from brain_meta where key = 'copied_at'")).fetchone()
    return row[0] if row else None


def _vector_literal(query_vec) -> str:
    """pgvector's text form, `[x,y,...]`. repr() of a Python float round-trips exactly."""
    return "[" + ",".join(repr(x) for x in _as_floats(query_vec)) + "]"


def _clamp_cosine(score) -> float:
    """Pinecone's score, forced back into the range a cosine can actually occupy.

    MEASURED, not defensive: querying the index with a stored unit vector returns its OWN
    record at scores between 0.999321 and 1.00135. A cosine of a unit vector with itself is
    exactly 1, and nothing above 1 is a cosine at all -- so those scores are coming from a
    quantized ANN representation, not from exact arithmetic. (The stored VALUES are exact:
    fetched vectors have norm 1.00000 and reproduce cos = 1.00000000 against themselves.)

    `Match.cosine` is documented as a real cosine and is read against ADR 0005's measured
    bands, so handing a caller 1.00135 would be handing them a number that cannot exist.
    Clamping reports the nearest value that can. The ~1.5e-3 of approximation error is real
    and is characterised in ask-naren/audit/equivalence_vector_store.py; it is not hidden by
    this, only kept inside the range.
    """
    return max(-1.0, min(1.0, float(score)))


def _bare_id(record_id: str) -> str:
    """`trigger_1234` -> `1234`. The pool keys on the pair_id, not on Pinecone's record id."""
    text = str(record_id)
    return text[len(_ID_PREFIX):] if text.startswith(_ID_PREFIX) else text


def _as_floats(query_vec) -> list[float]:
    return [float(x) for x in np.asarray(query_vec, dtype=np.float32).ravel()]


def _unit_rows(matrix: np.ndarray) -> np.ndarray:
    return matrix / np.maximum(np.linalg.norm(matrix, axis=1, keepdims=True), 1e-12)
