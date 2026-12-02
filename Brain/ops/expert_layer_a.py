#!/usr/bin/env python3
"""Layer A for a NEW expert: their own topic map, built by exactly the chain that built Naren's.

Plan: docs/superpowers/plans/2026-12-02-expert-brains-prateek-paul.md, step 3.

Naren's live map (union_base36) was made in three steps, and each is reused here unchanged,
only pointed at one expert's curated corpus (experts.yaml `corpus_dirs`) and speaker name:

    pool        parse every call with the EXPERT as the expert; collect the CLIENT turns
                (v2.layer_a.build_client_pool, turn mode). Free. Reports what is uncached.
    embed       gemini-embedding-2 @ 3072 through the gateway, one text per request
                (trial_pool_unit_gemini.embed_cached). Spends; resumable (the cache commits
                as it goes). Shares the gateway's 8-in-flight budget with production.
    cluster     UMAP(seed 42) + HDBSCAN(min 16) + merge 0.97 + the evidence triage + the
                centroid rescue (adjudication_ab.derive_clusters / compute_rescue), ONE fit,
                persisted to artifacts/<expert>_clusters.json. Free. Refuses to overwrite.
    adjudicate  calibration/adjudication_ab.py on those clusters, membership `base`,
                gemini-3.6-flash @ medium -- the base36 recipe (ops/rebuild_brain.py) -- as
                arm <expert>_base36. Spends ~1 chat call per cluster, sequential by design.

Refuses `naren`: his map is the live one and is never rebuilt by this tool. Writes only
artifacts; nothing touches Postgres, Pinecone or Naren's folders.

    python ops/expert_layer_a.py --expert paul pool
    python ops/expert_layer_a.py --expert paul embed --workers 6
    python ops/expert_layer_a.py --expert paul cluster
    python ops/expert_layer_a.py --expert paul adjudicate
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import subprocess
import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

BRAIN = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BRAIN))

from calibration import ARTIFACTS_DIR  # noqa: E402

CHAT_MODEL = "gemini-3.6-flash"          # base36 recipe, ops/rebuild_brain.py
REASONING = "medium"
WIDTH = 3072


def expert_or_refuse(key: str):
    if key == "naren":
        raise SystemExit("refusing naren: his topic map is the live one (union_base36) and "
                         "this tool only builds a NEW expert's map")
    from shared import experts
    return experts.get(key)


def clusters_path(key: str) -> Path:
    return ARTIFACTS_DIR / f"{key}_clusters.json"


def arm_name(key: str) -> str:
    return f"{key}_base36"


def recordings_spec(key: str) -> str:
    return ",".join(expert_or_refuse(key).corpus_dirs)


def child_env(key: str, base: dict | None = None) -> dict:
    """adjudication_ab parses through config.NAREN_SPEAKER_NAME and refuses on a pool
    mismatch; the child must parse with THIS expert as the expert. Process env beats .env
    (load_dotenv does not override), so this is all it takes."""
    env = dict(os.environ if base is None else base)
    env["NAREN_SPEAKER_NAME"] = expert_or_refuse(key).speaker_name
    return env


def adjudication_args(key: str) -> list[str]:
    return ["--arm", arm_name(key), "--recordings", recordings_spec(key),
            "--clusters-from", str(clusters_path(key).relative_to(BRAIN))
            if clusters_path(key).is_relative_to(BRAIN) else str(clusters_path(key)),
            "--membership", "base", "--chat-model", CHAT_MODEL,
            "--reasoning-effort", REASONING, "--budget", "100000"]


def build_pool(key: str) -> tuple[list[str], list[str]]:
    """The client-turn pool, built EXACTLY as adjudication_ab.build_clusters builds it
    (same file order via corpus_files, same parse, same turn unit) but with the expert's
    speaker name -- so the pool_sha the adjudication step checks will match."""
    from config import load_config
    from preprocessing.transcript_parser import parse_transcript, load_roster
    from v2.layer_a import build_client_pool
    from calibration.adjudication_ab import corpus_files

    e = expert_or_refuse(key)
    cfg = load_config()
    turns = []
    files = corpus_files(recordings_spec(key))
    for n, f in enumerate(files, 1):
        turns.extend(parse_transcript(str(f), cfg.joveo_speakers_lower,
                                      e.speaker_name.strip().lower(),
                                      roster=load_roster(str(f))))
        if n % 200 == 0 or n == len(files):
            print(f"  parsed {n}/{len(files)} calls", flush=True)
    return build_client_pool(turns, unit="turn")


def stage_pool(key: str) -> None:
    from calibration.layer_bc_arms import _load_cached
    texts, call_ids = build_pool(key)
    _, missing = _load_cached(texts, WIDTH)
    print(f"[pool] {key}: {len(texts):,} client turns over {len(set(call_ids))} calls; "
          f"{len(missing or []):,} not yet embedded")


def stage_embed(key: str, workers: int) -> None:
    from calibration.layer_bc_arms import _load_cached
    from calibration.trial_pool_unit_gemini import embed_cached
    texts, _ = build_pool(key)
    _, missing = _load_cached(texts, WIDTH)
    missing = sorted(set(missing or []))
    print(f"[embed] {len(missing):,} to fetch at {workers} workers", flush=True)
    if missing:
        embed_cached(missing, workers)
    _, still = _load_cached(texts, WIDTH)
    if still:
        raise SystemExit(f"{len(still)} turn(s) still uncached -- re-run embed")
    print("[embed] every client turn is cached; `cluster` spends nothing")


def stage_cluster(key: str) -> None:
    import numpy as np
    from shared.tuning import load_tuning
    from v2.layer_a import fit_topic_model
    from calibration.routing_bench import embed_cache_only
    from calibration.adjudication_ab import compute_rescue, derive_clusters, pool_sha
    from calibration.union_cluster_rescue import MERGE, MIN_CLUSTER_SIZE, SEED, t1_summary

    out = clusters_path(key)
    if out.exists():
        raise SystemExit(f"{out.name} exists -- refusing to overwrite the clustering "
                         f"`adjudicate` is keyed on. Delete it only if nothing was spent on it.")
    texts, call_ids = build_pool(key)
    total_calls = len(set(call_ids))
    vecs = embed_cache_only(texts)
    vecs = (vecs / (np.linalg.norm(vecs, axis=1, keepdims=True) + 1e-10)).astype(np.float32)
    print(f"[fit] {len(texts):,} turns / {total_calls} calls; UMAP(seed {SEED}) + "
          f"HDBSCAN(mcs {MIN_CLUSTER_SIZE}), one fit...", flush=True)
    tm, topics = fit_topic_model(texts, vecs, min_cluster_size=MIN_CLUSTER_SIZE)
    clusters = derive_clusters(texts, call_ids, vecs, total_calls, tm, np.array(topics),
                               load_tuning().layer_a)
    if not clusters:
        raise SystemExit("zero surviving clusters -- nothing to persist")
    base = [list(c["idxs"]) for c in clusters]
    n_added = compute_rescue(clusters, vecs, len(texts))
    rescued = [list(c["idxs"]) for c in clusters]
    t1 = t1_summary(len(texts), base, rescued)
    assert t1["rescued_turns"] == n_added, "rescue accounting mismatch"
    payload = {
        "identity": {"expert": key,
                     "started_at": datetime.datetime.now().isoformat(timespec="seconds"),
                     "seed": SEED, "min_cluster_size": MIN_CLUSTER_SIZE, "merge": MERGE,
                     "embedder": "gemini-embedding-2@3072", "pool_sha": pool_sha(texts),
                     "corpus": recordings_spec(key),
                     "n_turns": len(texts), "n_calls": total_calls,
                     "rescue_rule": "centroid_p25_in_process"},
        "t1": t1,
        "clusters": [{"cluster_id": c["cluster_id"], "keywords": c["keywords"],
                      "n_merged": c["n_merged"], "triage_verdict": c["verdict"],
                      "idxs_base": sorted(map(int, b)), "idxs_rescued": sorted(map(int, r))}
                     for c, b, r in zip(clusters, base, rescued)],
    }
    tmp = out.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, indent=1, default=float), encoding="utf-8")
    os.replace(tmp, out)
    print(f"[cluster] {t1['n_clusters']} clusters; noise {t1['noise_before']*100:.1f}% -> "
          f"{t1['noise_after']*100:.1f}% after rescue; sizes {t1['sizes_base']}")
    print(f"wrote {out.name}")


def stage_adjudicate(key: str) -> None:
    if not clusters_path(key).exists():
        raise SystemExit(f"{clusters_path(key).name} missing -- run `cluster` first")
    cmd = [sys.executable, "calibration/adjudication_ab.py", *adjudication_args(key)]
    print(" ".join(cmd[1:]), flush=True)
    rc = subprocess.call(cmd, cwd=str(BRAIN), env=child_env(key))
    if rc:
        raise SystemExit(f"adjudication exited {rc}; its checkpoint resumes at zero re-spend")
    from calibration.adjudication_ab import paths, t2_verdict
    art = json.loads(paths(arm_name(key))[1].read_text(encoding="utf-8-sig"))
    t2 = t2_verdict(art["stats"], art.get("served_models", {}))
    print(f"[T2] failed {t2['failed']}/{t2['n']} ({t2['failed_share']*100:.1f}%), served "
          f"{t2['served_models']} -> {'PASS' if t2['pass'] else 'FAIL'}")
    if not t2["pass"]:
        raise SystemExit("T2 failed: too many failed rows; do not use this map")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--expert", required=True)
    p.add_argument("stage", choices=("pool", "embed", "cluster", "adjudicate"))
    p.add_argument("--workers", type=int, default=6,
                   help="embed concurrency; the gateway allows 8 per key, shared with prod")
    a = p.parse_args()
    os.chdir(BRAIN)
    expert_or_refuse(a.expert)
    {"pool": lambda: stage_pool(a.expert),
     "embed": lambda: stage_embed(a.expert, a.workers),
     "cluster": lambda: stage_cluster(a.expert),
     "adjudicate": lambda: stage_adjudicate(a.expert)}[a.stage]()


if __name__ == "__main__":
    main()
