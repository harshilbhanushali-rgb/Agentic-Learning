"""Everything the Brain MCP reads: the Brain database (read-only), transcripts, the
suggested-courses file, and the embedder for meaning search. (Product docs are read by
shared/cortex_search.py from the local SQLite store; see server.py's search_docs.)

READ-ONLY, THREE TIMES OVER. The login is `ask_naren_service` (SELECT on seven Brain tables,
default_transaction_read_only on, 30s statement timeout -- ask_naren/db/grants.sql); this
module refuses an elevated login the way ops/serve_ask_naren.py does; and every session is
set read-only again here. The MCP can never change the Brain.

WHICH BRAIN. `BRAIN_MCP_DATABASE_URL` in Brain/.env -- the STAGING RDS Brain (production's
RDS is reachable only from inside its cluster). Staging holds the same Bridge/v3 Brain plus
Prateek and Paul that production was copied from on 2026-12-02.

WHICH SITUATIONS. Only coachable situations with a LIVE playbook -- the 120 that Ask Naren
itself answers from. Sink topics (filler, small talk, agendas) and superseded/placebo
playbooks never reach a course.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psycopg
import yaml
from dotenv import dotenv_values
from psycopg.rows import dict_row

BRAIN_DIR = Path(__file__).resolve().parent.parent

# The situations every tool works over. `s` is scenarios, `p` its live playbook.
LIVE = "s.is_coachable and p.status = 'live'"


def expert_of(scenario_key: str) -> str:
    return scenario_key.split(":", 1)[0] if ":" in (scenario_key or "") else "naren"


def call_date(filename: str) -> str | None:
    m = re.match(r"^(\d{4})(\d{2})(\d{2})_", filename or "")
    return f"{m[1]}-{m[2]}-{m[3]}" if m else None


class NotAllowed(Exception):
    """A request the MCP refuses: a write, an admin login, the shared gateway key."""


def _env() -> dict[str, str]:
    values = {**dotenv_values(BRAIN_DIR / ".env"), **os.environ}
    return {k: v for k, v in values.items() if v is not None}


class Brain:
    def __init__(self, database_url: str | None = None):
        self._url = database_url or _env().get("BRAIN_MCP_DATABASE_URL")
        if not self._url:
            raise NotAllowed("BRAIN_MCP_DATABASE_URL is not set in Brain/.env -- the read-only "
                             "ask_naren_service URL of the staging RDS Brain goes there")
        self._conn: psycopg.Connection | None = None

    # -- database -------------------------------------------------------------------------

    def _connect(self) -> psycopg.Connection:
        import sys
        sys.path.insert(0, str(BRAIN_DIR))
        from ask_naren.db import connection_url
        conn = psycopg.connect(connection_url(self._url), autocommit=True, row_factory=dict_row)
        # On EVERY database, not only RDS: a login that can write is refused outright.
        # (pg_write_all_data/rds_superuser simply match nothing where they do not exist.)
        elevated = conn.execute(
            """select (r.rolsuper or r.rolcreaterole or r.rolcreatedb or r.rolbypassrls)
                      or exists (select 1 from pg_roles s
                                 where s.rolname in ('rds_superuser', 'pg_write_all_data')
                                   and pg_has_role(current_user, s.oid, 'MEMBER')) as e
               from pg_roles r where r.rolname = current_user""").fetchone()["e"]
        if elevated:
            conn.close()
            raise NotAllowed("BRAIN_MCP_DATABASE_URL logs in as an ADMIN. Use the read-only "
                             "ask_naren_service login.")
        conn.execute("set search_path = brain, extensions")
        conn.execute("set default_transaction_read_only = on")
        conn.execute("set statement_timeout = '60s'")
        return conn

    @staticmethod
    def _dropped(e: Exception) -> bool:
        """A lost connection (laptop slept, RDS dropped an idle one) -- worth one reconnect.
        A statement TIMEOUT is an OperationalError too, and retrying it would only double the
        wait, so it is not."""
        return (isinstance(e, (psycopg.OperationalError, psycopg.InterfaceError))
                and not isinstance(e, psycopg.errors.QueryCanceled))

    def rows(self, sql: str, params: tuple | dict = ()) -> list[dict[str, Any]]:
        for attempt in (1, 2):
            try:
                if self._conn is None or self._conn.closed:
                    self._conn = self._connect()
                return self._conn.execute(sql, params).fetchall()
            except psycopg.Error as e:
                if not self._dropped(e) or attempt == 2:
                    raise
                self._conn = None
        return []

    def readonly_sql(self, sql: str, limit: int) -> tuple[list[str], list[tuple], bool]:
        """One SELECT on a THROWAWAY connection, closed afterwards: whatever the statement
        sets (`select set_config('default_transaction_read_only','off',false)`, a different
        search_path) dies with it and never reaches the tools' own connection. Returns
        (columns, at most `limit` rows, whether more rows existed)."""
        if not re.match(r"^\s*(select|with)\b", sql, re.I) or ";" in sql.strip().rstrip(";"):
            raise NotAllowed("only a single SELECT (or WITH ... SELECT) statement is allowed")
        conn = self._connect()
        try:
            with conn.transaction():
                conn.execute("set transaction read only")
                cur = conn.cursor(row_factory=psycopg.rows.tuple_row)
                cur.execute(sql.strip().rstrip(";"))
                cols = [d.name for d in cur.description or []]
                got = cur.fetchmany(limit + 1)
            return cols, got[:limit], len(got) > limit
        finally:
            conn.close()

    # -- situations -----------------------------------------------------------------------

    def situations(self) -> list[dict]:
        return self.rows(f"""
            select s.scenario_key, s.business_description, s.bloom_level, s.support_calls,
                   (select count(*) from kb_pairs k where k.scenario_key = s.scenario_key)
                     as exchanges
            from scenarios s join playbooks p on p.scenario_id = s.scenario_id
            where {LIVE} order by s.support_calls desc""")

    def situation(self, key: str) -> dict | None:
        found = self.rows(f"""
            select s.scenario_key, s.business_description, s.keyphrases, s.soft_skills,
                   s.bloom_level, s.support_calls, p.situation_signature, p.arc, p.key_moves,
                   p.signature_language, p.pitfalls_and_variants, p.n_evidence
            from scenarios s join playbooks p on p.scenario_id = s.scenario_id
            where {LIVE} and s.scenario_key = %s""", (key,))
        return found[0] if found else None

    def live_keys(self) -> list[str]:
        return [r["scenario_key"] for r in self.rows(
            f"select s.scenario_key from scenarios s join playbooks p "
            f"on p.scenario_id = s.scenario_id where {LIVE}")]

    def masking_seeds(self) -> tuple[list[str], list[str]]:
        """Names the database itself knows, for the Masker: every call filename (its
        `<account>_joveo_` part) and every client domain a playbook cites as evidence. So
        masking does not depend only on which transcripts happen to be on this disk."""
        files = [r["filename"] for r in self.rows("select filename from calls")]
        accounts = [r["a"] for r in self.rows(
            """select distinct e->>'account' as a
               from playbooks p,
                    jsonb_array_elements(coalesce(p.key_moves, '[]'::jsonb)) mv,
                    jsonb_array_elements(coalesce(mv->'evidence', '[]'::jsonb)) e
               where e->>'account' is not null
               union
               select distinct x->>'account' from playbooks p,
                    jsonb_array_elements(coalesce(p.signature_language, '[]'::jsonb)) x
               where x->>'account' is not null""")]
        return files, accounts

    # -- exchanges ------------------------------------------------------------------------

    _EXCHANGE_COLS = """k.pair_id, k.call_id, c.filename, k.scenario_key, k.turn_index,
                        k.trigger_text, k.response_text"""

    def is_live(self, key: str) -> bool:
        return bool(self.rows(
            f"select 1 from scenarios s join playbooks p on p.scenario_id = s.scenario_id "
            f"where {LIVE} and s.scenario_key = %s", (key,)))

    def exchanges_by_typicality(self, key: str, limit: int, offset: int) -> list[dict]:
        """A situation's exchanges, the most TYPICAL first: nearest the average of all its
        exchanges' vectors. The biggest situations hold hundreds of exchanges and some
        stragglers that belong elsewhere (the noise-topic ticket); typical-first puts the
        clear examples where a course writer looks."""
        return self.rows(f"""
            with c0 as (select avg(t.embedding) as v from trigger_vectors t
                        join kb_pairs k on k.pair_id = t.pair_id where k.scenario_key = %s)
            select {self._EXCHANGE_COLS}, 1 - (t.embedding <=> c0.v) as typicality
            from kb_pairs k join calls c on c.call_id = k.call_id
            join trigger_vectors t on t.pair_id = k.pair_id cross join c0
            where k.scenario_key = %s
            order by t.embedding <=> c0.v limit %s offset %s""", (key, key, limit, offset))

    def search(self, query_vec, keys: list[str], limit: int) -> list[dict]:
        from ask_naren.vector_store import _vector_literal
        return self.rows(f"""
            with q as (select %s::vector as v)
            select {self._EXCHANGE_COLS}, 1 - (t.embedding <=> q.v) as similarity
            from trigger_vectors t join kb_pairs k on k.pair_id = t.pair_id
            join calls c on c.call_id = k.call_id cross join q
            where k.scenario_key = any(%s)
            order by t.embedding <=> q.v limit %s""", (_vector_literal(query_vec), keys, limit))

    def search_words(self, words: str, keys: list[str], limit: int) -> list[dict]:
        words = (words or "").strip()
        if not words:
            raise NotAllowed("search needs some words")
        # The words are literal: %, _ and \ are ILIKE wildcards unless escaped.
        pattern = "%" + re.sub(r"([\\%_])", r"\\\1", words) + "%"
        return self.rows(f"""
            select {self._EXCHANGE_COLS}
            from kb_pairs k join calls c on c.call_id = k.call_id
            where k.scenario_key = any(%s)
              and (k.trigger_text ilike %s or k.response_text ilike %s)
            order by k.pair_id limit %s""", (keys, pattern, pattern, limit))

    def exchange(self, pair_id: int) -> dict | None:
        found = self.rows(f"""select {self._EXCHANGE_COLS} from kb_pairs k
                              join calls c on c.call_id = k.call_id where k.pair_id = %s""",
                          (pair_id,))
        return found[0] if found else None


# -- meaning search's embedder ------------------------------------------------------------

class Embedder:
    """Query vectors for meaning search (exchanges and product docs alike: one embedding
    space, gemini-embedding-2 @ 3072), on the PERSONAL gateway key and never the shared one.

    The gateway's budget (8 requests in flight) belongs to the KEY, and each process keeps
    its own limiter -- so a second process on the shared key breaks production's budget
    invisibly (CLAUDE.md; ADR 0010). This MCP is such a process, so it refuses the shared key
    outright rather than trusting itself to be light. It needs no database, so docs search
    works without BRAIN_MCP_DATABASE_URL."""

    def __init__(self, brain_dir: Path = BRAIN_DIR):
        self._dir = brain_dir
        self._client = None

    def embed(self, text: str) -> list[float]:
        if self._client is None:
            personal = (dotenv_values(self._dir / ".env.personal").get("LLM_GATEWAY_KEY")
                        or "").strip()
            if not personal:
                raise NotAllowed("meaning search needs your personal gateway key as "
                                 "LLM_GATEWAY_KEY in Brain/.env.personal; use search_mode="
                                 "'words' meanwhile")
            # The shared key can reach this process two ways -- Brain/.env and the shell's
            # environment -- and the personal key must be neither.
            shared = {(dotenv_values(self._dir / ".env").get("LLM_GATEWAY_KEY") or "").strip(),
                      (os.environ.get("LLM_GATEWAY_KEY") or "").strip()} - {""}
            if personal in shared:
                raise NotAllowed("Brain/.env.personal holds the SHARED gateway key; meaning "
                                 "search must not run on it (it is production's budget)")
            import sys
            sys.path.insert(0, str(BRAIN_DIR))
            from shared.gateway import GatewayClient
            self._client = GatewayClient(api_key=personal)
        return self._client.embed_one(text)


# -- transcripts ----------------------------------------------------------------------------

@dataclass(frozen=True)
class TranscriptLine:
    index: int
    speaker: str
    role: str   # "expert" | "joveo" | "client" | "other"
    text: str


def corpus_dirs() -> list[Path]:
    """Every folder a Brain transcript can be in: each expert's corpus and pull folders."""
    import sys
    sys.path.insert(0, str(BRAIN_DIR))
    from shared import experts
    dirs: list[Path] = []
    for e in experts.all_experts():
        dirs += [BRAIN_DIR / d for d in e.corpus_dirs] + [BRAIN_DIR / e.pull_dir]
    dirs.append(BRAIN_DIR / "csm_recordings")
    return [d for d in dict.fromkeys(dirs) if d.is_dir()]


def find_transcript(filename: str) -> Path | None:
    for d in corpus_dirs():
        if (d / filename).is_file():
            return d / filename
    return None


def transcript(filename: str, expert_key: str) -> list[TranscriptLine] | None:
    """The call, parsed by the same parser that built the Brain, so kb_pairs.turn_index
    points at the same line (checked on 12 random exchanges, 2026-12-04: the stored index is
    the client's line; the expert's reply follows 1-3 lines later)."""
    import sys
    sys.path.insert(0, str(BRAIN_DIR))
    from preprocessing.transcript_parser import SpeakerRole, load_roster, parse_transcript
    from shared import experts

    path = find_transcript(filename)
    if path is None:
        return None
    expert = experts.get(expert_key)
    joveo = frozenset(n.strip().lower() for n in _env().get("JOVEO_SPEAKER_NAMES", "").split(",")
                      if n.strip())
    turns = parse_transcript(str(path), joveo, expert.speaker_name.lower(),
                             load_roster(str(path)))
    out = []
    for t in turns:
        if t.speaker_raw.strip().lower() == expert.speaker_name.lower():
            role = "expert"
        elif t.role == SpeakerRole.CLIENT:
            role = "client"
        elif t.role in (SpeakerRole.NAREN, SpeakerRole.JOVEO_OTHER):
            role = "joveo"
        else:
            role = "other"
        out.append(TranscriptLine(t.index, t.speaker_raw, role, t.text))
    return out


# -- suggested courses ----------------------------------------------------------------------

def suggested_courses() -> dict | None:
    """Brain/buckets.yaml, or None when this machine has no copy. The file is git-ignored on
    purpose: it names Prateek's and Paul's situations, some of which describe partner deals,
    and the repository is public (2026-12-04)."""
    path = BRAIN_DIR / "buckets.yaml"
    if not path.is_file():
        return None
    return yaml.safe_load(path.read_text(encoding="utf-8"))["buckets"]
