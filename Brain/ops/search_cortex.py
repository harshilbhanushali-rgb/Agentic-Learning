"""Ask the Cortex docs a question from the command line (one embedding call per query).

    .venv/bin/python Brain/ops/search_cortex.py "how does panel interview scheduling work"
    .venv/bin/python Brain/ops/search_cortex.py "UTM tracking" --project ai-job-advertising -k 3
"""
from __future__ import annotations

import argparse
import pathlib
import sys

from dotenv import load_dotenv

BRAIN = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BRAIN))
load_dotenv(BRAIN / ".env")

from shared.cortex_search import CortexIndex  # noqa: E402
from shared.gateway import GatewayClient  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("query")
    ap.add_argument("-k", type=int, default=5)
    ap.add_argument("--project", action="append", help="limit to a project slug (repeatable)")
    args = ap.parse_args()

    index = CortexIndex.load()
    hits = index.search(GatewayClient().embed_one(args.query), k=args.k, projects=args.project)
    for h in hits:
        print(f"\n[{h.score:.3f}] {h.breadcrumb}\n  {h.url}\n  context: {h.context}")
        print("  " + h.text[:400].replace("\n", "\n  "))


if __name__ == "__main__":
    main()
