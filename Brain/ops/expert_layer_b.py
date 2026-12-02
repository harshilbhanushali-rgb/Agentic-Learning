#!/usr/bin/env python3
"""Layer B for a NEW expert: their topics and their exchanges, as artifacts. Writes no database.

Plan: docs/superpowers/plans/2026-12-02-expert-brains-prateek-paul.md, steps 3 (topic rows
and vectors, the end of Layer A) and 4.

Production code, pointed at one expert -- the same calls ops/ship_layer_b.py makes for Naren:

  * pairs     calibration.layer_bc_arms.build_pairs (production extract_pairs at s0/a0) over
              the expert's curated corpus, parsed with THE EXPERT as the expert (this process
              sets NAREN_SPEAKER_NAME to their speaker name before anything reads config), with
              backchannel bridging ON exactly as the live bridge-v3 Brain was extracted.
  * topics    scenario_map_from_rows over artifacts/adjudication_ab_<expert>_base36.json, every
              key prefixed (`paul:...`), so routing can only choose among THIS expert's topics
              and no key can collide with Naren's.
  * vectors   topic texts (description + keyphrases) and any uncached client line are fetched
              through the gateway (`run` spends; `plan` is free). Response vectors are NOT
              fetched: production search (pgvector, ADR 0008's successor) uses trigger vectors
              only.
  * routing   production v1.layer_b.assign_scenarios through the cache-only shim.

Writes artifacts/<expert>_scenarios.json (rows in ship_union_taxonomy's shape plus `expert`)
and artifacts/<expert>_layer_b.json (every routed pair). The additive loader (plan step 7)
reads both. Refuses naren.

    python ops/expert_layer_b.py --expert paul plan
    python ops/expert_layer_b.py --expert paul run
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import sys
from collections import Counter
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

BRAIN = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BRAIN))

from calibration import ARTIFACTS_DIR  # noqa: E402

WIDTH = 3072
PRIMARY_TOPIC_SENTINEL = "ungrouped"     # ops/ship_union_taxonomy.py, same reason


def expert_or_refuse(key: str):
    if key == "naren":
        raise SystemExit("refusing naren: his Layer B is the live one; this tool only "
                         "builds a NEW expert's")
    from shared import experts
    return experts.get(key)


def out_paths(key: str) -> tuple[Path, Path]:
    return ARTIFACTS_DIR / f"{key}_scenarios.json", ARTIFACTS_DIR / f"{key}_layer_b.json"


def taxonomy_rows(key: str, arm: str | None = None) -> list[dict]:
    from calibration.layer_bc_arms import taxonomy_path
    path = taxonomy_path(arm or f"{key}_base36")
    if not path.exists():
        raise SystemExit(f"{path.name} missing -- run ops/expert_layer_a.py adjudicate first")
    art = json.loads(path.read_text(encoding="utf-8-sig"))
    if art.get("limit"):
        raise SystemExit(f"{path.name} is a --limit path test, not a taxonomy")
    return art["rows"]


def _check_retire(smap: dict, retire: set[str]) -> None:
    unknown = sorted(set(retire) - set(smap))
    if unknown:
        raise SystemExit(f"--retire names no topic in this taxonomy: {', '.join(unknown)}")


def prefixed_scenario_map(key: str, rows: list[dict], retire: set[str] = frozenset()) -> dict:
    """`retire`: base topic keys demoted to noise (not coachable, hidden from search) -- e.g. a
    topic built from hiring rounds that slipped into the corpus. Routing still sees them, so
    their exchanges stay filed there instead of being pushed into a neighbouring topic."""
    from calibration.layer_bc_arms import scenario_map_from_rows
    e = expert_or_refuse(key)
    smap, _ = scenario_map_from_rows(rows)
    _check_retire(smap, retire)
    out = {}
    for k, v in smap.items():
        pk = e.scenario_key(k)
        out[pk] = {**v, "scenario_key": pk}
        if k in retire:
            out[pk].update(is_coachable=False, cluster_kind="retired")
    return out


def scenario_rows(key: str, rows: list[dict], retire: set[str] = frozenset()) -> list[dict]:
    """The topic rows to load -- ship_union_taxonomy.build_rows' shape, prefixed, plus the
    expert. Same four-kind rule (via scenario_map_from_rows): merged rows contribute no key."""
    from calibration.layer_bc_arms import scenario_map_from_rows
    e = expert_or_refuse(key)
    smap, cluster_of_key = scenario_map_from_rows(rows)
    _check_retire(smap, retire)
    by_cluster = {r.get("cluster_id"): r for r in rows}
    out = []
    for k, info in sorted(smap.items()):
        src = by_cluster.get(cluster_of_key.get(k), {})
        out.append({
            "scenario_key": e.scenario_key(k),
            "expert": key,
            "primary_topic": PRIMARY_TOPIC_SENTINEL,
            "business_description": info["business_description"],
            "keyphrases": list(info["keyphrases"]),
            "soft_skills": list(src.get("soft_skills") or []),
            "bloom_level": src.get("bloom_level") or "understand",
            "is_coachable": info["is_coachable"] and k not in retire,
            "cluster_kind": "retired" if k in retire else info["cluster_kind"],
            "support_calls": int(src.get("calls") or 0),
            "support_clauses": int(src.get("n_items") or 0),
            "call_coverage": float(src.get("coverage") or 0.0),
            "triage_verdict": src.get("triage"),
            "adjudication_reason": src.get("reason"),
            "primary_topic_key": None,
        })
    return out


def speak_as(key: str) -> None:
    """Make every config read in THIS process parse with the expert as the expert. Process env
    beats Brain/.env (load_dotenv does not override)."""
    os.environ["NAREN_SPEAKER_NAME"] = expert_or_refuse(key).speaker_name
    # The live Brain (bridge-v3) was extracted with backchannel bridging ON (ops/rebuild_bridge.py
    # sets it); an expert's exchanges must follow the same extraction rule.
    os.environ["BRAIN_BRIDGE_BACKCHANNELS"] = "1"


def build_expert_pairs(key: str) -> list[dict]:
    from calibration.layer_bc_arms import build_pairs, parse_corpus
    speak_as(key)
    pairs: list[dict] = []
    stems: set[str] = set()
    for d in expert_or_refuse(key).corpus_dirs:
        parsed = parse_corpus(d)
        mine = {p.stem for _, p, _ in parsed}
        if stems & mine:
            raise SystemExit(f"transcript stems collide across {key}'s corpus folders")
        stems |= mine
        pairs += build_pairs(d, "s0", "a0", parsed=parsed)
    return pairs


def stage_plan(key: str, arm: str | None = None, retire: set[str] = frozenset()) -> None:
    from calibration.layer_bc_arms import _load_cached
    from shared.scenario_vectors import scenario_text
    pairs = build_expert_pairs(key)
    smap = prefixed_scenario_map(key, taxonomy_rows(key, arm), retire)
    trig = sorted({p["trigger_text"] for p in pairs})
    _, tmiss = _load_cached(trig, WIDTH)
    _, smiss = _load_cached(sorted({scenario_text(v) for v in smap.values()}), WIDTH)
    print(f"[plan] {key}: {len(pairs):,} exchanges from "
          f"{len({p['call_filename'] for p in pairs})} calls; {len(smap)} topics "
          f"({sum(v['is_coachable'] for v in smap.values())} coachable)")
    print(f"[plan] to embed: {len(smiss or [])} topic texts, {len(tmiss or [])} client lines "
          f"(of {len(trig):,}). `run` fetches these, then routes.")


def stage_run(key: str, workers: int, arm: str | None = None,
              retire: set[str] = frozenset()) -> None:
    from calibration.layer_bc_arms import _load_cached, install_embedder_shim
    from calibration.trial_pool_unit_gemini import embed_cached
    from shared.scenario_vectors import scenario_text

    pairs = build_expert_pairs(key)
    rows = taxonomy_rows(key, arm)
    smap = prefixed_scenario_map(key, rows, retire)
    topic_texts = sorted({scenario_text(v) for v in smap.values()})
    trig = sorted({p["trigger_text"] for p in pairs})
    for label, texts in (("topic texts", topic_texts), ("client lines", trig)):
        _, miss = _load_cached(texts, WIDTH)
        miss = sorted(set(miss or []))
        print(f"[vectors] {label}: {len(miss):,} to fetch", flush=True)
        if miss:
            embed_cached(miss, workers)
        _, still = _load_cached(texts, WIDTH)
        if still:
            raise SystemExit(f"{len(still)} {label} still uncached -- re-run `run`")

    install_embedder_shim(WIDTH)
    from v1.layer_b import assign_scenarios
    assign_scenarios(pairs, smap, None)
    for p in pairs:
        if not p["scenario_key"].startswith(expert_or_refuse(key).scenario_prefix):
            raise SystemExit(f"routing produced a non-{key} key {p['scenario_key']!r}")
        p["expert"] = key

    coach = [p for p in pairs if smap[p["scenario_key"]]["is_coachable"]]
    per_topic = Counter(p["scenario_key"] for p in coach)
    stats = {"pairs": len(pairs), "calls": len({p["call_filename"] for p in pairs}),
             "topics": len(smap), "coachable_topics": sum(v["is_coachable"] for v in smap.values()),
             "coachable_pairs": len(coach), "sink_share": 1 - len(coach) / max(len(pairs), 1),
             "coachable_topics_with_pairs": len(per_topic)}
    scen_out, pairs_out = out_paths(key)
    stamp = datetime.datetime.now().isoformat(timespec="seconds")
    meta = {"expert": key, "built_at": stamp, "taxonomy_arm": arm or f"{key}_base36",
            "retired": sorted(retire)}
    for path, body in ((scen_out, {**meta, "rows": scenario_rows(key, rows, retire)}),
                       (pairs_out, {**meta, "stats": stats,
                                    "pairs": [{k: p[k] for k in (
                                        "call_filename", "turn_index", "trigger_text",
                                        "response_text", "scenario_key", "scenario_keys",
                                        "expert")} for p in pairs]})):
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(body, indent=1, default=float), encoding="utf-8")
        os.replace(tmp, path)
    print(f"[route] {stats['pairs']:,} exchanges -> {stats['coachable_pairs']:,} under a "
          f"coachable topic (sink share {stats['sink_share']:.1%}); "
          f"{stats['coachable_topics_with_pairs']}/{stats['coachable_topics']} coachable topics "
          f"hold at least one exchange")
    print("  largest:", ", ".join(f"{k} {n}" for k, n in per_topic.most_common(8)))
    print(f"wrote {scen_out.name}, {pairs_out.name}. No database was touched.")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--expert", required=True)
    p.add_argument("stage", choices=("plan", "run"))
    p.add_argument("--workers", type=int, default=6)
    p.add_argument("--taxonomy-arm", default=None,
                   help="adjudication arm to use (default <expert>_base36)")
    p.add_argument("--retire", default="",
                   help="comma-separated BASE topic keys to demote to noise (recorded in output)")
    a = p.parse_args()
    os.chdir(BRAIN)
    expert_or_refuse(a.expert)
    retire = {k.strip() for k in a.retire.split(",") if k.strip()}
    if a.stage == "plan":
        stage_plan(a.expert, a.taxonomy_arm, retire)
    else:
        stage_run(a.expert, a.workers, a.taxonomy_arm, retire)


if __name__ == "__main__":
    main()
