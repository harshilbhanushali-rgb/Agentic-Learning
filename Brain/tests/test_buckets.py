"""buckets.yaml (suggested courses) stays well-formed: every situation in at most one bucket.

The file is git-ignored (it names Prateek's and Paul's situations; the repo is public), so
this test runs only on a machine that has a copy. Whether the keys still match the live Brain
is checked against the database by the MCP's suggest_courses (an unknown key shows
calls=None); this test needs no database.
"""
from collections import Counter
from pathlib import Path

import pytest
import yaml

BUCKETS = Path(__file__).resolve().parent.parent / "buckets.yaml"


@pytest.mark.skipif(not BUCKETS.is_file(), reason="Brain/buckets.yaml is local-only")
def test_buckets_are_well_formed_and_disjoint():
    buckets = yaml.safe_load(BUCKETS.read_text(encoding="utf-8"))["buckets"]
    assert buckets
    seen = Counter()
    for key, b in buckets.items():
        assert b.get("title") and b.get("outcome") and b.get("situations"), key
        seen.update(b["situations"])
    assert [k for k, n in seen.items() if n > 1] == []
    prefixes = {k.split(":", 1)[0] for k in seen if ":" in k}
    assert prefixes <= {"prateek", "paul"}
