#!/usr/bin/env python3
"""Layer C for a NEW expert: a playbook per coachable topic, through the UNCHANGED machinery.

Plan: docs/superpowers/plans/2026-12-02-expert-brains-prateek-paul.md, step 5.

calibration/playbook_backfill.py is the validated Layer C path (gemini-3.6-flash @ medium,
MIN_EVIDENCE_PER_MOVE=3, quote-relevance rule, verbatim snap, PB0/PB1, collapsed documents
excluded by the loader). It is wired to Naren in exactly three places, and this driver swaps
those three inputs and nothing else:

  * the exchanges  `playbook_validation.build_pv_substrate` re-parses and re-routes Naren's two
                   folders -> here, the expert's routed pairs from artifacts/<x>_layer_b.json,
                   coachable topics only (retired topics and sinks are excluded).
  * the accounts   `flag_proper_noun_clusters.account_map("recordings"/"recordings_pull_keep")`
                   -> the same function over the expert's corpus folder(s).
  * the topics     `quote_floor_ab.scenario_map_from_db` reads the LIVE database -> here,
                   artifacts/<x>_scenarios.json.

Every coachable topic is attempted, the same rule as Naren's rebuild; a document that
collapses below the 3-move floor is excluded downstream exactly as for him. Artifacts are
`pbf_<expert>_*` (playbook_backfill.arts). The process is FORBIDDEN from opening a database
connection (psycopg.connect raises), so "writes no database" is enforced, not promised.
Loading the playbooks is the additive loader's job (plan step 7). Refuses naren.

    python ops/expert_layer_c.py --expert paul               # evidence + budget, no chat spend
    python ops/expert_layer_c.py --expert paul --synthesize  # spends chat calls
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from collections import defaultdict
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

BRAIN = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BRAIN))

from calibration import ARTIFACTS_DIR  # noqa: E402

PLAYBOOK_CEILING = 450        # ops/rebuild_bridge.py's values for a whole Brain
TOPUP_CEILING = 20_000


def expert_or_refuse(key: str):
    if key == "naren":
        raise SystemExit("refusing naren: his playbooks are the live ones; this tool only "
                         "builds a NEW expert's")
    from shared import experts
    return experts.get(key)


def tag_for(key: str, shard: tuple[int, int] | None = None) -> str:
    return f"{key}_s{shard[0]}of{shard[1]}" if shard else key


def parse_shard(text: str) -> tuple[int, int]:
    try:
        i, n = (int(x) for x in text.split("/"))
    except ValueError:
        raise SystemExit(f"--shard must look like 2/5, got {text!r}")
    if not 1 <= i <= n:
        raise SystemExit(f"--shard {text}: i must be between 1 and n")
    return i, n


def shard_keys(keys: list[str], i: int, n: int) -> list[str]:
    """Every n-th topic of the sorted list, starting at i: disjoint, covers everything."""
    return sorted(keys)[i - 1::n]


def use_personal_key(path: Path) -> None:
    """Load the operator's personal gateway key from its own git-ignored file into THIS
    process only (GatewayClient reads LLM_GATEWAY_KEY at construction). Never printed."""
    from dotenv import dotenv_values
    key = (dotenv_values(path).get("LLM_GATEWAY_KEY") or "") if path.exists() else ""
    if not key:
        raise SystemExit(f"no LLM_GATEWAY_KEY in {path.name} -- the personal key file is missing")
    os.environ["LLM_GATEWAY_KEY"] = key


def merge_shards(key: str, n: int, expected: list[str] | None = None) -> None:
    """Join pbf_<key>_s<i>of<n>_{evidence,playbooks,snapped} into pbf_<key>_*, the names the
    loader and the report read. Refuses to overwrite, refuses shards built from different
    layer_b/scenarios inputs, and (given `expected`) refuses unless the shards cover exactly
    those topics. Nothing is written unless every check passes."""
    out = {k: ARTIFACTS_DIR / f"pbf_{key}_{k}.json" for k in ("evidence", "playbooks", "snapped")}
    for p in out.values():
        if p.exists():
            raise SystemExit(f"{p.name} exists -- refusing to overwrite a merged result")
    ev = {"identity": None, "per_scenario": {}}
    pb = {"identity": None, "calls_used": 0, "documents": {}}
    sn = {"identity": None, "documents": {}}
    for i in range(1, n + 1):
        t = tag_for(key, (i, n))
        parts = {k: json.loads((ARTIFACTS_DIR / f"pbf_{t}_{k}.json").read_text(encoding="utf-8-sig"))
                 for k in out}
        for merged, part, field in ((ev, parts["evidence"], "per_scenario"),
                                    (pb, parts["playbooks"], "documents"),
                                    (sn, parts["snapped"], "documents")):
            clash = set(merged[field]) & set(part[field])
            if clash:
                raise SystemExit(f"shard {i} repeats {sorted(clash)[:3]} -- shards overlap")
            merged[field].update(part[field])
            merged["identity"] = merged["identity"] or part.get("identity")
        pb["calls_used"] += int(parts["playbooks"].get("calls_used") or 0)
        same = {f: (ev["identity"] or {}).get(f) for f in ("corpus_sha", "taxonomy_sha")}
        mine = {f: (parts["evidence"].get("identity") or {}).get(f) for f in same}
        if mine != same:
            raise SystemExit(f"shard {i} was built from different inputs ({mine} vs {same}) "
                             "-- rebuild it from the current layer_b/scenarios")
    if expected is not None and set(ev["per_scenario"]) != set(expected):
        miss, extra = set(expected) - set(ev["per_scenario"]), set(ev["per_scenario"]) - set(expected)
        raise SystemExit(f"shards do not cover the coachable topics exactly: missing "
                         f"{sorted(miss)[:3]}, extra {sorted(extra)[:3]}")
    for k, body in (("evidence", ev), ("playbooks", pb), ("snapped", sn)):
        out[k].write_text(json.dumps(body, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"[merge] {key}: {len(sn['documents'])} playbooks from {n} shards, "
          f"{pb['calls_used']} chat calls -> {out['snapped'].name}")


def load_artifacts(key: str) -> tuple[dict, dict]:
    s, b = ARTIFACTS_DIR / f"{key}_scenarios.json", ARTIFACTS_DIR / f"{key}_layer_b.json"
    for p in (s, b):
        if not p.exists():
            raise SystemExit(f"{p.name} missing -- run ops/expert_layer_b.py first")
    return (json.loads(s.read_text(encoding="utf-8-sig")),
            json.loads(b.read_text(encoding="utf-8-sig")))


def coachable_keys(scen: dict) -> list[str]:
    return sorted(r["scenario_key"] for r in scen["rows"] if r["is_coachable"])


def scenario_map_from_artifact(scen: dict) -> dict:
    """Same dict shape quote_floor_ab.scenario_map_from_db returns."""
    return {r["scenario_key"]: {"scenario_key": r["scenario_key"],
                                "business_description": r["business_description"],
                                "keyphrases": r["keyphrases"],
                                "is_coachable": r["is_coachable"],
                                "cluster_kind": r["cluster_kind"]} for r in scen["rows"]}


def substrate_from_artifacts(scen: dict, lb: dict) -> dict:
    """What build_evidence reads from build_pv_substrate: by_key (coachable topics only) plus
    the two identity hashes it records."""
    keep = set(coachable_keys(scen))
    by_key: dict[str, list[dict]] = defaultdict(list)
    for p in lb["pairs"]:
        if p["scenario_key"] in keep:
            by_key[p["scenario_key"]].append(p)
    h = hashlib.sha256()
    for p in sorted(lb["pairs"], key=lambda p: (p["call_filename"], p["turn_index"])):
        h.update(f"{p['call_filename']}|{p['turn_index']}|{p['trigger_text']}|"
                 f"{p['response_text']}\n".encode("utf-8"))
    tax = hashlib.sha256("\n".join(sorted(
        f"{r['scenario_key']}|{r['is_coachable']}|{r['business_description']}"
        for r in scen["rows"])).encode("utf-8")).hexdigest()[:16]
    return {"by_key": dict(by_key), "corpus_sha": h.hexdigest()[:16], "taxonomy_sha": tax}


def expert_account_map(key: str) -> dict[str, str]:
    from calibration.flag_proper_noun_clusters import account_map
    acct: dict[str, str] = {}
    for d in expert_or_refuse(key).corpus_dirs:
        a, _ = account_map(d)
        acct.update(a)
    if not acct:
        raise SystemExit(f"no client accounts found in {key}'s corpus (missing rosters?)")
    return acct


def forbid_database() -> None:
    import psycopg

    def _refuse(*_a, **_k):
        raise SystemExit("expert_layer_c must not open a database connection")
    psycopg.connect = _refuse


def install_expert_inputs(key: str) -> list[str]:
    """Swap the three Naren-wired inputs in-process. Each is imported INSIDE the function
    that uses it, so replacing the module attribute is what that function will read."""
    import calibration.flag_proper_noun_clusters as fpn
    import calibration.playbook_validation as pv
    import calibration.quote_floor_ab as qf

    scen, lb = load_artifacts(key)
    sub = substrate_from_artifacts(scen, lb)
    smap = scenario_map_from_artifact(scen)
    acct = expert_account_map(key)
    pv.build_pv_substrate = lambda: sub
    fpn.account_map = lambda _dir: (dict(acct), {})
    qf.scenario_map_from_db = lambda: smap
    return coachable_keys(scen)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--expert", required=True)
    p.add_argument("--synthesize", action="store_true", help="SPENDS chat calls")
    p.add_argument("--ceiling", type=int, default=PLAYBOOK_CEILING)
    p.add_argument("--topup-ceiling", type=int, default=TOPUP_CEILING)
    p.add_argument("--shard", default=None, help="i/n: build every n-th topic from the i-th")
    p.add_argument("--merge", type=int, default=0, help="n: join n finished shards and exit")
    p.add_argument("--gateway-key", choices=("shared", "personal"), default="shared",
                   help="personal = Brain/.env.personal's key, loaded into this process only")
    p.add_argument("--max-parallel", type=int, default=0,
                   help="requests in flight from this process (BRAIN_GATEWAY_MAX_PARALLEL)")
    a = p.parse_args()
    os.chdir(BRAIN)
    expert_or_refuse(a.expert)
    if a.merge:
        merge_shards(a.expert, a.merge, coachable_keys(load_artifacts(a.expert)[0]))
        return
    if a.max_parallel:                       # read at import time by shared.gateway
        os.environ["BRAIN_GATEWAY_MAX_PARALLEL"] = str(a.max_parallel)
    if a.gateway_key == "personal":
        use_personal_key(BRAIN / ".env.personal")
    forbid_database()
    shard = parse_shard(a.shard) if a.shard else None
    keys = install_expert_inputs(a.expert)
    if shard:
        keys = shard_keys(keys, *shard)

    from calibration import playbook_backfill as pb
    tag = tag_for(a.expert, shard)
    A = pb.arts(tag)
    print(f"[run] {a.expert}: {len(keys)} coachable topic(s), model={pb.CHAT_MODEL} "
          f"reasoning={pb.REASONING}, key={a.gateway_key}, artifacts=pbf_{tag}_*")
    if A["evidence"].exists():
        ev = json.loads(A["evidence"].read_text(encoding="utf-8-sig"))
        print(f"[select] reusing {A['evidence'].name}")
    else:
        ev = pb.build_evidence(keys, a.topup_ceiling)
        A["evidence"].write_text(json.dumps(ev, indent=1, ensure_ascii=False), encoding="utf-8")
        print(f"[write] {A['evidence'].name}")
    n = sum((len(v["selected"]) + pb.BATCH_MAX - 1) // pb.BATCH_MAX + 1
            for v in ev["per_scenario"].values())
    print(f"[budget] ~{n} chat calls if nothing retries (ceiling {a.ceiling})")
    if not a.synthesize:
        print("DRY -- no chat spent. Re-run with --synthesize.")
        return
    pb.synthesize(ev, A, a.ceiling)
    pb.report(ev, A)


if __name__ == "__main__":
    main()
