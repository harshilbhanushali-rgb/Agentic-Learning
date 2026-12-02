"""The `expert` column and Naren's fingerprint: the one definition both expert loaders share.

Since 2026-12-02 a Brain can hold more than Naren (plan:
docs/superpowers/plans/2026-12-02-expert-brains-prateek-paul.md). Two tools add an expert,
and both must leave every one of Naren's rows exactly as it was:

  * ops/add_expert_to_brain.py   from a laptop, from the expert's artifacts (staging);
  * admin_setup.run_experts      inside the deployment, from staging into production.

Lives under ask_naren/db so it ships in the deployed image (ops/ does not).
"""
from __future__ import annotations

EXPERT_TABLES = ("calls", "scenarios", "kb_pairs")
#: The fingerprint keys that describe Naren's DATA, as opposed to this database's own
#: bookkeeping (`meta_sum` covers brain_meta, whose copied_at/copied_from differ between two
#: databases holding the very same Brain). Two databases "hold the same Naren" when these match.
DATA_KEYS = ("calls", "calls_sum", "scenarios", "scenarios_sum", "pairs", "pairs_sum",
             "vectors", "vectors_sum", "playbooks_sum")


def has_expert_columns(conn) -> dict[str, bool]:
    got = {r[0] for r in conn.execute(
        "select table_name from information_schema.columns where table_schema = 'brain' "
        "and column_name = 'expert' and table_name = any(%s)", (list(EXPERT_TABLES),))}
    return {t: t in got for t in EXPERT_TABLES}


def add_expert_columns(conn) -> None:
    """`expert TEXT NOT NULL DEFAULT 'naren'`: a constant default, so Postgres adds it without
    rewriting the table, and every existing row reads 'naren'. Same as db/schema.sql."""
    for t in EXPERT_TABLES:
        conn.execute(f"alter table brain.{t} add column if not exists "
                     f"expert text not null default 'naren'")


def naren_fingerprint(conn) -> dict:
    """Counts and checksums of every row that is NOT another expert's. Before the column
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
      -- loaded_at as epoch, not text: timestamptz renders in the SESSION's time zone, and
      -- two logins comparing the same Brain must not disagree on that (bug hunt 2026-12-02)
      (select md5(coalesce(string_agg(v.pair_id || '|' || v.model || '|'
                  || extract(epoch from v.loaded_at)::text, ',' order by v.pair_id), ''))
         from brain.trigger_vectors v join brain.kb_pairs p using (pair_id)
         where {naren('kb_pairs', 'p')}),
      (select md5(coalesce(string_agg(pb.playbook_id || '|' || pb.status || '|'
                  || pb.scenario_key || '|' || md5(pb.key_moves::text), ','
                  order by pb.playbook_id), ''))
         from brain.playbooks pb join brain.scenarios s using (scenario_id)
         where {naren('scenarios', 's')}),
      (select md5(coalesce(string_agg(key || '=' || value, ',' order by key), ''))
         from brain.brain_meta where key not like 'expert:%%')
    """
    r = conn.execute(q).fetchone()
    names = DATA_KEYS + ("meta_sum",)
    return dict(zip(names, r))


def changed(before: dict, after: dict, keys=None) -> list[str]:
    return sorted(k for k in (keys or before) if before.get(k) != after.get(k))
