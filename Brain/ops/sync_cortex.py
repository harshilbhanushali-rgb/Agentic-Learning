"""Keep a local mirror of Cortex's published product docs. Read-only against Cortex.

Follows the Cortex Knowledge API guide (kept locally, not in this repo): the first run drains GET /export (following
`nextPage`) and saves the `checkpoint`; every later run asks only for what changed since that
checkpoint and applies it (upsert `items`, remove `deleted`, drop `removedProjects`). The
checkpoint is written only AFTER the run is fully drained and applied, so a crash mid-sync just
repeats the same delta next time. A 410 (expired checkpoint) or 400 (bad cursor) falls back to a
full re-sync, as the guide says.

Token and base URL come from Brain/.env (CORTEX_KB_TOKEN, CORTEX_KB_BASE), never the command line.

Writes Brain/cortex_kb/pages.json  {"<project>/<slugPath>": item}   (git-ignored)
       Brain/cortex_kb/state.json  {"checkpoint", "synced_at", "pages"}

    .venv/bin/python Brain/ops/sync_cortex.py            # first run = full sync, then deltas
    .venv/bin/python Brain/ops/sync_cortex.py --full     # ignore the checkpoint, re-sync everything
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import json
import os
import pathlib
import time
import urllib.error
import urllib.parse
import urllib.request

from dotenv import load_dotenv

BRAIN = pathlib.Path(__file__).resolve().parents[1]
OUT = BRAIN / "cortex_kb"
PAGES, STATE = OUT / "pages.json", OUT / "state.json"

load_dotenv(BRAIN / ".env")
BASE = os.environ["CORTEX_KB_BASE"].rstrip("/")
HEADERS = {"Authorization": f"Bearer {os.environ['CORTEX_KB_TOKEN']}", "Accept": "application/json"}


class CheckpointRejected(Exception):
    """410 expired checkpoint or 400 malformed cursor: the guide says re-sync in full."""


def get(path: str, **params) -> dict:
    url = f"{BASE}{path}?" + urllib.parse.urlencode(params)
    for attempt in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=HEADERS), timeout=120) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code in (400, 410):
                raise CheckpointRejected(f"HTTP {e.code}") from e
            if e.code in (401, 403) or attempt == 3:
                raise
        except (urllib.error.URLError, TimeoutError):
            if attempt == 3:
                raise
        time.sleep(2 ** attempt)
    raise RuntimeError("unreachable")


def export(since: str | None) -> tuple[list, list, list, str]:
    items, deleted, removed, checkpoint, cursor = [], [], [], None, None
    while True:
        params = {"limit": 200}
        if since:
            params["since"] = since
        if cursor:
            params["cursor"] = cursor
        d = get("/export", **params)
        items += d["items"]
        deleted += d.get("deleted", [])
        removed += d.get("removedProjects", [])
        checkpoint = d.get("checkpoint") or checkpoint
        cursor = d.get("nextPage")
        if not cursor:
            break
    if not checkpoint:
        raise RuntimeError("export drained without a checkpoint; not saving a partial state")
    return items, deleted, removed, checkpoint


def write_atomic(path: pathlib.Path, data: object) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False))
    tmp.replace(path)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--full", action="store_true", help="ignore the saved checkpoint")
    args = ap.parse_args()

    OUT.mkdir(parents=True, exist_ok=True)
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    since = None if args.full else state.get("checkpoint")
    if since and not PAGES.exists():
        # a checkpoint without the mirror it belongs to: a delta applied to nothing would be saved
        # as the whole mirror, and the next chunk run would delete every chunk it no longer sees
        print("state.json has a checkpoint but pages.json is missing; doing a full sync")
        since = None
    pages = json.loads(PAGES.read_text()) if since else {}

    try:
        items, deleted, removed, checkpoint = export(since)
    except CheckpointRejected as e:
        print(f"checkpoint rejected ({e}); doing a full re-sync")
        since, pages = None, {}
        items, deleted, removed, checkpoint = export(None)

    changed = sum(1 for it in items
                  if pages.get(f"{it['project']}/{it['slugPath']}", {}).get("contentHash") != it.get("contentHash"))
    for it in items:
        pages[f"{it['project']}/{it['slugPath']}"] = it
    for d in deleted:
        pages.pop(f"{d['project']}/{d['slugPath']}", None)
    for proj in removed:
        for k in [k for k in pages if k.startswith(f"{proj}/")]:
            pages.pop(k)

    write_atomic(PAGES, pages)  # pages first, checkpoint last: a crash in between repeats the delta
    projects = {p["slug"]: p.get("name") or p["slug"] for p in get("/projects").get("projects", [])}
    write_atomic(STATE, {"checkpoint": checkpoint, "pages": len(pages), "projects": projects,
                         "synced_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")})

    kind = "delta" if since else "full sync"
    print(f"{kind}: {len(items)} items received ({changed} new or changed), {len(deleted)} deleted, "
          f"{len(removed)} projects removed -> {len(pages)} pages held")
    if not since:
        by = collections.Counter(p["project"] for p in pages.values())
        words = sum(len((p.get("body") or "").split()) for p in pages.values())
        print(f"  ~{words:,} words of markdown across {len(by)} projects")


if __name__ == "__main__":
    main()
