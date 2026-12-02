#!/usr/bin/env python3
"""ADD ONE EXPERT TO A BRAIN DATABASE -- additively. Naren's rows are never touched.

Plan: docs/superpowers/plans/2026-12-02-expert-brains-prateek-paul.md, steps 6 and 7.

What it writes, all in ONE transaction on the target:
  * the `expert` column on brain.calls / scenarios / kb_pairs if missing
    (`TEXT NOT NULL DEFAULT 'naren'`: a constant default, so Postgres adds it without
    rewriting the table and every existing row reads 'naren');
  * the expert's topics        from artifacts/<x>_scenarios.json (sinks and retired included,
                                 exactly as Naren's Brain keeps its sinks; only coachable ones
                                 are answerable);
  * their calls                a call already in the Brain (both were on it) is REUSED, not
                                 copied, and an exchange whose (call, turn) is already taken is
                                 skipped and counted -- kb_pairs is unique on (call, turn);
  * their exchanges            from artifacts/<x>_layer_b.json;
  * their trigger vectors      from the LOCAL cache (Brain/gemini_embed_cache.db), never
                                 Pinecone, never the gateway -- refuses if any is missing;
  * their playbooks            from artifacts/pbf_<x>_snapped.json, status 'live', arm 'real';
                                 schema-collapsed documents excluded, as for Naren;
  * brain_meta 'expert:<x>'    what was added, from which artifacts, when.

Safety:
  * DRY RUN IS THE DEFAULT (`plan`). `apply` writes; `remove` deletes only the expert's rows.
  * Refuses if the expert's topics or exchanges are already there (no upsert, no overwrite).
  * Fingerprints Naren's rows (counts + checksums of calls, topics, exchanges, vector ids,
    playbooks, brain_meta) before and after, INSIDE the transaction, and rolls back if
    anything differs.
  * Refuses the production database (it is not reachable from a laptop anyway; production
    gets experts through a separate step, plan step 10).
  * The URL comes from Brain/.env (`--to` names the variable; default ASK_NAREN_MIGRATE_URL,
    the staging RDS master login). Never on a command line, never printed.

A running Ask Naren keeps the pool it loaded at startup: restart it to see the expert.

    python ops/add_expert_to_brain.py plan   --expert prateek
    python ops/add_expert_to_brain.py apply  --expert prateek
    python ops/add_expert_to_brain.py remove --expert prateek          # dry run
    python ops/add_expert_to_brain.py remove --expert prateek --yes
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

BRAIN = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BRAIN))

ARTIFACTS = BRAIN / "artifacts"
TARGET_ENV = "ASK_NAREN_MIGRATE_URL"
WIDTH = 3072
EXPERT_TABLES = ("calls", "scenarios", "kb_pairs")
PRODUCTION_HOST_MARK = "coder-pets-tray"      # the production RDS instance's name


class Refused(Exception):
    """Nothing was written."""


class _DryRun(Exception):
    """Raised inside the transaction so a dry run rolls back even the column DDL."""


# ---------------------------------------------------------------------------------------
# what the expert's artifacts say should land
# ---------------------------------------------------------------------------------------

def expert_or_refuse(key: str):
    if key == "naren":
        raise Refused("refusing naren: his rows ARE the Brain; this tool only adds or removes "
                      "a NEW expert's")
    from shared import experts
    return experts.get(key)


def _read(name: str) -> dict:
    p = ARTIFACTS / name
    if not p.exists():
        raise Refused(f"{name} missing -- build the expert through Layer C first")
    return json.loads(p.read_text(encoding="utf-8-sig"))


def build_rows(key: str, artifacts: dict | None = None) -> dict:
    """Everything to insert, checked for internal consistency BEFORE touching a database."""
    a = artifacts or {"scen": _read(f"{key}_scenarios.json"), "lb": _read(f"{key}_layer_b.json"),
                      "pb": _read(f"pbf_{key}_snapped.json")}
    prefix = f"{key}:"
    scen = a["scen"]["rows"]
    keys = [r["scenario_key"] for r in scen]
    bad = [k for k in keys if not k.startswith(prefix)]
    if bad:
        raise Refused(f"topic keys without the '{prefix}' prefix: {bad[:3]}")
    if len(set(keys)) != len(keys):
        raise Refused("duplicate topic keys in the scenarios artifact")
    known = set(keys)
    coachable = {r["scenario_key"] for r in scen if r["is_coachable"]}

    pairs = []
    seen: set[tuple[str, int]] = set()
    for p in a["lb"]["pairs"]:
        if p["scenario_key"] not in known:
            raise Refused(f"an exchange is filed under {p['scenario_key']!r}, which is not one "
                          f"of {key}'s topics")
        t = (p["call_filename"], int(p["turn_index"]))
        if t in seen:
            raise Refused(f"two exchanges at the same (call, turn) {t}")
        seen.add(t)
        sk = p.get("scenario_keys") or [p["scenario_key"]]
        if isinstance(sk, str):
            raise Refused("scenario_keys is a string, expected a list")
        pairs.append({"call_filename": p["call_filename"], "turn_index": int(p["turn_index"]),
                      "scenario_key": p["scenario_key"], "scenario_keys": list(sk),
                      "trigger_text": p["trigger_text"], "response_text": p["response_text"]})

    playbooks, collapsed = [], []
    identity = a["pb"].get("identity") or {}
    for doc_key, d in a["pb"]["documents"].items():
        if (d.get("snap_log") or {}).get("schema_collapsed"):
            collapsed.append(doc_key)
            continue
        if d["arm"] != "real":
            raise Refused(f"unexpected arm {d['arm']!r} in {doc_key}")
        if d["scenario"] not in coachable:
            raise Refused(f"playbook for {d['scenario']!r}, which is not a coachable topic")
        playbooks.append({"scenario_key": d["scenario"], "n_evidence": int(d["n_evidence"]),
                          "playbook": d["playbook"], "snap_log": d.get("snap_log"),
                          "donor": d.get("donor")})
    if len({p["scenario_key"] for p in playbooks}) != len(playbooks):
        raise Refused("two playbooks for one topic")
    return {"scenarios": scen, "pairs": pairs, "playbooks": playbooks, "collapsed": collapsed,
            "playbook_identity": identity, "coachable": sorted(coachable),
            "taxonomy_arm": a["scen"].get("taxonomy_arm"),
            "retired": a["scen"].get("retired") or []}


def cached_vectors(texts: list[str]):
    from calibration.layer_bc_arms import _load_cached
    from calibration.trial_pool_unit_gemini import CACHE, EMBED_DIMS, EMBED_MODEL
    if EMBED_DIMS != WIDTH:
        raise Refused(f"cache width {EMBED_DIMS} != {WIDTH}")
    if not CACHE.exists():
        raise Refused(f"the embedding cache is not at {CACHE}")
    mat, missing = _load_cached(texts, WIDTH)
    if mat is None:
        raise Refused(f"the local cache has no vector for {len(missing)} of {len(texts)} "
                      f"trigger texts -- fill it first; never fetch vectors from Pinecone")
    return mat, EMBED_MODEL


def _binary_rows():
    """The one definition of pgvector's binary COPY rows, from ops/copy_brain_to_rds.py."""
    spec = importlib.util.spec_from_file_location(
        "copy_brain_to_rds", BRAIN / "ops" / "copy_brain_to_rds.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod._binary_rows


# ---------------------------------------------------------------------------------------
# the database side
# ---------------------------------------------------------------------------------------

def has_expert_columns(conn) -> dict[str, bool]:
    got = {r[0] for r in conn.execute(
        "select table_name from information_schema.columns where table_schema = 'brain' "
        "and column_name = 'expert' and table_name = any(%s)", (list(EXPERT_TABLES),))}
    return {t: t in got for t in EXPERT_TABLES}


def add_expert_columns(conn) -> None:
    for t in EXPERT_TABLES:
        conn.execute(f"alter table brain.{t} add column if not exists "
                     f"expert text not null default 'naren'")


def naren_fingerprint(conn) -> dict:
    """Counts and checksums of every row that is NOT a new expert's. Before the column
    exists, every row is Naren's."""
    cols = has_expert_columns(conn)

    def naren(t: str, alias: str = "") -> str:
        a = f"{alias}." if alias else ""
        return f"{a}expert = 'naren'" if cols[t] else "true"

    q = f"""
    select
      (select count(*) from brain.calls where {naren('calls')}),
      (select md5(coalesce(string_agg(call_id || '|' || filename, ',' order by call_id), ''))
         from brain.calls where {naren('calls')}),
      (select count(*) from brain.scenarios where {naren('scenarios')}),
      (select md5(coalesce(string_agg(scenario_id || '|' || scenario_key || '|' || is_coachable
                  || '|' || cluster_kind || '|' || business_description, ','
                  order by scenario_id), '')) from brain.scenarios where {naren('scenarios')}),
      (select count(*) from brain.kb_pairs where {naren('kb_pairs')}),
      (select md5(coalesce(string_agg(pair_id || '|' || call_id || '|'
                  || coalesce(scenario_id, 0) || '|' || coalesce(scenario_key, '') || '|'
                  || turn_index || '|' || md5(trigger_text || '|' || response_text), ','
                  order by pair_id), '')) from brain.kb_pairs where {naren('kb_pairs')}),
      (select count(*) from brain.trigger_vectors v join brain.kb_pairs p using (pair_id)
         where {naren('kb_pairs', 'p')}),
      (select md5(coalesce(string_agg(v.pair_id || '|' || v.model || '|' || v.loaded_at, ','
                  order by v.pair_id), ''))
         from brain.trigger_vectors v join brain.kb_pairs p using (pair_id)
         where {naren('kb_pairs', 'p')}),
      (select count(*) from brain.trigger_vectors),
      (select md5(coalesce(string_agg(pb.playbook_id || '|' || pb.status || '|'
                  || pb.scenario_key || '|' || md5(pb.key_moves::text), ','
                  order by pb.playbook_id), ''))
         from brain.playbooks pb join brain.scenarios s using (scenario_id)
         where {naren('scenarios', 's')}),
      (select md5(coalesce(string_agg(key || '=' || value, ',' order by key), ''))
         from brain.brain_meta where key not like 'expert:%%')
    """
    r = conn.execute(q).fetchone()
    names = ("calls", "calls_sum", "scenarios", "scenarios_sum", "pairs", "pairs_sum",
             "vectors", "vectors_sum", "vectors_all", "playbooks_sum", "meta_sum")
    out = dict(zip(names, r))
    out.pop("vectors_all")        # changes by design when an expert's vectors land
    return out


def expert_presence(conn, key: str) -> dict:
    cols = has_expert_columns(conn)
    scen = conn.execute("select count(*) from brain.scenarios where scenario_key like %s",
                        (f"{key}:%",)).fetchone()[0]
    pairs = conn.execute("select count(*) from brain.kb_pairs where expert = %s",
                         (key,)).fetchone()[0] if cols["kb_pairs"] else 0
    meta = conn.execute("select count(*) from brain.brain_meta where key = %s",
                        (f"expert:{key}",)).fetchone()[0]
    return {"scenarios": scen, "pairs": pairs, "meta": meta}


def overlap(conn, rows: dict) -> dict:
    files = sorted({p["call_filename"] for p in rows["pairs"]})
    existing = {r[0]: r[1] for r in conn.execute(
        "select filename, call_id from brain.calls where filename = any(%s)", (files,))}
    taken = 0
    if existing:
        taken_set = {(f, t) for f, t in conn.execute(
            "select c.filename, p.turn_index from brain.kb_pairs p join brain.calls c "
            "using (call_id) where c.filename = any(%s)", (list(existing),))}
        taken = sum((p["call_filename"], p["turn_index"]) in taken_set for p in rows["pairs"])
    return {"calls": len(files), "calls_already_there": len(existing),
            "exchanges_already_taken": taken}


def insert_expert(conn, key: str, rows: dict, mat, model: str) -> dict:
    sc_cols = ("scenario_key", "primary_topic", "business_description", "keyphrases",
               "soft_skills", "bloom_level", "is_coachable", "cluster_kind", "support_calls",
               "support_clauses", "call_coverage", "triage_verdict", "adjudication_reason")
    ids: dict[str, int] = {}
    for r in rows["scenarios"]:
        ids[r["scenario_key"]] = conn.execute(
            f"insert into brain.scenarios ({', '.join(sc_cols)}, expert) values "
            f"({', '.join(['%s'] * len(sc_cols))}, %s) returning scenario_id",
            [r.get(c) if c not in ("keyphrases", "soft_skills") else (r.get(c) or [])
             for c in sc_cols] + [key]).fetchone()[0]

    conn.execute("""create temp table _xp (call_filename text, turn_index int,
                    scenario_key text, scenario_keys text[], trigger_text text,
                    response_text text) on commit drop""")
    with conn.cursor().copy("copy _xp from stdin") as cp:
        for p in rows["pairs"]:
            cp.write_row((p["call_filename"], p["turn_index"], p["scenario_key"],
                          p["scenario_keys"], p["trigger_text"], p["response_text"]))
    new_calls = conn.execute(
        "insert into brain.calls (filename, expert) select distinct call_filename, %s "
        "from _xp on conflict (filename) do nothing", (key,)).rowcount
    added = conn.execute("""
        insert into brain.kb_pairs (call_id, scenario_id, scenario_key, scenario_keys,
                                    turn_index, trigger_text, response_text, expert)
        select c.call_id, s.scenario_id, x.scenario_key, x.scenario_keys, x.turn_index,
               x.trigger_text, x.response_text, %s
        from _xp x join brain.calls c on c.filename = x.call_filename
                   join brain.scenarios s on s.scenario_key = x.scenario_key
        order by x.call_filename, x.turn_index
        on conflict (call_id, turn_index) do nothing""", (key,)).rowcount

    landed = conn.execute("select pair_id, trigger_text from brain.kb_pairs where expert = %s "
                          "order by pair_id", (key,)).fetchall()
    index = {}
    texts = [p["trigger_text"] for p in rows["pairs"]]
    for i, t in enumerate(texts):
        index.setdefault(t, i)
    pair_ids = [pid for pid, _ in landed]
    vecs = mat[[index[t] for _, t in landed]]
    with conn.cursor().copy("copy brain.trigger_vectors (pair_id, embedding, model) "
                            "from stdin (format binary)") as cp:
        for chunk in _binary_rows()(pair_ids, vecs, model):
            cp.write(chunk)

    from shared.storage import assign_move_ids
    for d in rows["playbooks"]:
        b = d["playbook"]
        conn.execute("""
            insert into brain.playbooks
              (scenario_id, scenario_key, arm, status, source_artifact, donor_scenario_key,
               n_evidence, situation_signature, arc, key_moves, signature_language,
               pitfalls_and_variants, layer_d_checks, snap_log, identity)
            values (%s, %s, 'real', 'live', %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s::jsonb,
                    %s::jsonb, %s::jsonb, %s::jsonb, %s::jsonb)""",
            (ids[d["scenario_key"]], d["scenario_key"], f"pbf_{key}_snapped.json", d["donor"],
             d["n_evidence"], b["situation_signature"], json.dumps(b.get("arc", [])),
             json.dumps(assign_move_ids(b.get("key_moves", []))),
             json.dumps(b.get("signature_language", [])),
             json.dumps(b.get("pitfalls_and_variants", [])),
             json.dumps(b.get("layer_d_checks", [])),
             json.dumps(d["snap_log"]) if d["snap_log"] is not None else None,
             json.dumps(rows["playbook_identity"])))
    return {"scenarios": len(ids), "calls_new": new_calls, "pairs": added,
            "pairs_skipped": len(rows["pairs"]) - added, "vectors": len(pair_ids),
            "playbooks": len(rows["playbooks"])}


def remove_expert(conn, key: str) -> dict:
    if not all(has_expert_columns(conn).values()):
        raise Refused("no expert columns -- nothing of any expert's was ever added here")
    n = {}
    n["vectors"] = conn.execute(
        "delete from brain.trigger_vectors where pair_id in "
        "(select pair_id from brain.kb_pairs where expert = %s)", (key,)).rowcount
    n["playbooks"] = conn.execute(
        "delete from brain.playbooks where scenario_id in "
        "(select scenario_id from brain.scenarios where expert = %s)", (key,)).rowcount
    n["pairs"] = conn.execute("delete from brain.kb_pairs where expert = %s", (key,)).rowcount
    n["scenarios"] = conn.execute("delete from brain.scenarios where expert = %s",
                                  (key,)).rowcount
    n["calls"] = conn.execute(
        "delete from brain.calls c where c.expert = %s and not exists "
        "(select 1 from brain.kb_pairs p where p.call_id = c.call_id)", (key,)).rowcount
    n["meta"] = conn.execute("delete from brain.brain_meta where key = %s",
                             (f"expert:{key}",)).rowcount
    return n


# ---------------------------------------------------------------------------------------

def target_url(env: str) -> str:
    from dotenv import dotenv_values
    url = os.environ.get(env) or dotenv_values(BRAIN / ".env").get(env)
    if not url:
        raise Refused(f"{env} is not set in Brain/.env")
    if PRODUCTION_HOST_MARK in (urlparse(url).hostname or ""):
        raise Refused("refusing the production database: experts reach production through "
                      "plan step 10, never this script")
    return url


def check_fingerprint(before: dict, after: dict) -> None:
    diff = {k: (before[k], after[k]) for k in before if before[k] != after[k]}
    if diff:
        raise Refused(f"Naren's rows changed ({sorted(diff)}) -- ROLLED BACK")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("action", choices=("plan", "apply", "remove"))
    ap.add_argument("--expert", required=True)
    ap.add_argument("--to", default=TARGET_ENV, help="Brain/.env variable naming the target")
    ap.add_argument("--yes", action="store_true", help="remove: actually delete")
    a = ap.parse_args(argv)
    try:
        expert_or_refuse(a.expert)
        url = target_url(a.to)
        import psycopg
        from ask_naren.db import connection_url
        rows = mat = model = None
        if a.action != "remove":
            rows = build_rows(a.expert)
            mat, model = cached_vectors([p["trigger_text"] for p in rows["pairs"]])
            print(f"[artifacts] {a.expert}: {len(rows['scenarios'])} topics "
                  f"({len(rows['coachable'])} coachable, {len(rows['retired'])} retired), "
                  f"{len(rows['pairs'])} exchanges, {len(rows['playbooks'])} playbooks "
                  f"({len(rows['collapsed'])} collapsed, excluded); all vectors cached ({model})")
        # autocommit, so conn.transaction() below is THE transaction, not a savepoint
        with psycopg.connect(connection_url(url), connect_timeout=30, autocommit=True) as conn:
            src = conn.execute("select value from brain.brain_meta where key = 'source'"
                               ).fetchone()
            print(f"[target] {a.to}: Brain '{src[0] if src else '?'}', "
                  f"expert columns {has_expert_columns(conn)}")
            try:
                with conn.transaction():
                    before = naren_fingerprint(conn)
                    print(f"[naren] calls {before['calls']}, topics {before['scenarios']}, "
                          f"exchanges {before['pairs']}, vectors {before['vectors']}")
                    if a.action == "remove":
                        n = remove_expert(conn, a.expert)
                        print(f"[remove] {n}")
                        check_fingerprint(before, naren_fingerprint(conn))
                        if not a.yes:
                            raise _DryRun
                    else:
                        there = expert_presence(conn, a.expert)
                        if any(there.values()):
                            raise Refused(f"{a.expert} is already in this Brain {there} -- "
                                          f"`remove` first; this tool never overwrites")
                        print(f"[overlap] {overlap(conn, rows)}")
                        add_expert_columns(conn)
                        n = insert_expert(conn, a.expert, rows, mat, model)
                        print(f"[insert] {n}")
                        check_fingerprint(before, naren_fingerprint(conn))
                        print("[naren] unchanged (fingerprint identical)")
                        if a.action == "plan":
                            raise _DryRun
                        conn.execute(
                            "insert into brain.brain_meta (key, value) values (%s, %s)",
                            (f"expert:{a.expert}", json.dumps({
                                "added_at": datetime.now(timezone.utc).isoformat(
                                    timespec="seconds"),
                                "taxonomy_arm": rows["taxonomy_arm"],
                                "retired": rows["retired"], **n,
                                "playbook_identity": rows["playbook_identity"]})))
            except _DryRun:
                print("DRY RUN -- everything above was done inside a transaction and ROLLED "
                      "BACK. Nothing was written.")
                return 0
        print(f"COMMITTED. Restart Ask Naren to load {a.expert}'s exchanges.")
        return 0
    except Refused as e:
        print(f"REFUSED: {e}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
