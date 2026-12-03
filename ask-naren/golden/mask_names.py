"""Mask every expert's name to "the expert" in converse.py runs, and in a built blind packet,
so a blind reader cannot tell runs apart by whose calls an answer names (2026-12-02).

    python mask_names.py run1.json [run2.json ...]     # writes run1.masked.json, ...
    python mask_names.py --packet <name>.packet.json   # masks the packet in place (baseline too)
"""
import json
import re
import sys

NAMES = re.compile(r"\b(Naren|Prateek|Paul)\b")


def mask(text):
    return NAMES.sub("the expert", text) if isinstance(text, str) else text


if sys.argv[1] == "--packet":
    packet = json.load(open(sys.argv[2], encoding="utf-8"))
    for case in packet:
        case["answers"] = {k: mask(v) for k, v in case["answers"].items()}
    json.dump(packet, open(sys.argv[2], "w", encoding="utf-8"), indent=1, ensure_ascii=False)
else:
    for path in sys.argv[1:]:
        runs = json.load(open(path, encoding="utf-8"))
        for r in runs:
            for k in ("answer", "quote", "message", "question"):
                r["response"][k] = mask(r["response"].get(k)) if k in r["response"] else None
            r["response"] = {k: v for k, v in r["response"].items() if v is not None}
        json.dump(runs, open(path.replace(".json", ".masked.json"), "w", encoding="utf-8"), indent=1)
