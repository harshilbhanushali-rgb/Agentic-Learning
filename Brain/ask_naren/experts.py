"""Whose words an exchange, a topic or a playbook is.

Since 2026-12-02 a Brain can hold more than Naren (plan:
docs/superpowers/plans/2026-12-02-expert-brains-prateek-paul.md). A new expert's topic keys
carry their key as a prefix -- `prateek:talent_crm_search` -- and Naren's carry none, so the
expert is read off the scenario_key that every exchange, playbook and citation already has.
Deliberately NOT off the `expert` database column: this code ships to production before
production's Brain has that column, and it must then read every row as Naren's.

The one definition, so no two places can disagree about whose words a line is.
"""
from __future__ import annotations

NAREN = "naren"


def expert_of(scenario_key: str | None) -> str:
    key = scenario_key or ""
    return key.split(":", 1)[0] if ":" in key else NAREN


def name_of(expert: str) -> str:
    return (expert or NAREN).capitalize()


def speaker(scenario_key: str | None) -> str:
    """The display name of whoever replied in an exchange filed under this topic."""
    return name_of(expert_of(scenario_key))


def topic_slug(scenario_key: str | None) -> str:
    """The topic key without its expert prefix -- what a person reads."""
    key = scenario_key or ""
    return key.split(":", 1)[1] if ":" in key else key


def is_naren(scenario_key: str | None) -> bool:
    return expert_of(scenario_key) == NAREN
