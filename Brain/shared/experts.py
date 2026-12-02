"""The expert registry: experts.yaml, loaded and checked.

An expert is someone whose calls the Brain learns from. Naren was the only one, hard-wired as
`NAREN_SPEAKER_NAME` plus the `recordings/` and `recordings_pull_keep/` folders. The registry
names those, so a pipeline run can be pointed at Prateek or Paul with `--expert`, while
`--expert naren` stays exactly today's run.

A malformed file raises at load, like tuning.yaml: a typo must not quietly turn into a
default that points a run at the wrong corpus.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml

_DEFAULT_PATH = Path(__file__).parent.parent / "experts.yaml"
_REQUIRED = ("name", "speaker_name", "email", "corpus_dirs", "pull_dir", "scenario_prefix")


@dataclass(frozen=True)
class Expert:
    key: str
    name: str
    speaker_name: str
    email: str
    corpus_dirs: tuple[str, ...]
    pull_dir: str
    scenario_prefix: str

    def scenario_key(self, base_key: str) -> str:
        """The stored topic key for one of this expert's topics."""
        return f"{self.scenario_prefix}{base_key}"


def load(path: Path = _DEFAULT_PATH) -> dict[str, Expert]:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    entries = raw.get("experts")
    if not isinstance(entries, dict) or not entries:
        raise ValueError(f"{path}: no `experts:` mapping")
    out: dict[str, Expert] = {}
    for key, body in entries.items():
        missing = [f for f in _REQUIRED if f not in (body or {})]
        if missing:
            raise ValueError(f"{path}: expert {key!r} is missing {', '.join(missing)}")
        dirs = body["corpus_dirs"]
        if not isinstance(dirs, list) or not dirs:
            raise ValueError(f"{path}: expert {key!r} needs a non-empty corpus_dirs list")
        out[key] = Expert(
            key=key, name=body["name"], speaker_name=body["speaker_name"],
            email=body["email"].lower(), corpus_dirs=tuple(dirs),
            pull_dir=body["pull_dir"], scenario_prefix=body["scenario_prefix"] or "")
    return out


_CACHE: dict[str, Expert] | None = None


def all_experts() -> list[Expert]:
    global _CACHE
    if _CACHE is None:
        _CACHE = load()
    return list(_CACHE.values())


def get(key: str) -> Expert:
    by_key = {e.key: e for e in all_experts()}
    if key not in by_key:
        raise KeyError(f"unknown expert {key!r}; experts.yaml has {', '.join(sorted(by_key))}")
    return by_key[key]
