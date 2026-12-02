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


def join_names(names) -> str:
    """"Naren", "Naren and Paul", "Naren, Prateek and Paul"."""
    names = list(names)
    if not names:
        return ""
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def in_order(keys) -> list[str]:
    """Expert keys Naren first, then alphabetically -- the one order every list uses."""
    return sorted(set(keys), key=lambda k: (k != NAREN, k))


def roster(pairs) -> list[dict]:
    """Who is in this Brain and how many answerable exchanges each has, Naren first --
    what GET /experts reports and the site builds its "Answer from" chips from (B3,
    2026-12-03). Read off the loaded pool, so it can never name someone whose calls this
    process cannot search."""
    counts: dict[str, int] = {}
    for pair in pairs:
        key = expert_of(pair.get("scenario_key"))
        counts[key] = counts.get(key, 0) + 1
    return [{"key": k, "name": name_of(k), "exchanges": counts[k]} for k in in_order(counts)]


# -- whom the CSM chose to consult, for the question being answered (2026-12-02) ----------------
#
# The site lets a CSM tick any combination of experts. The choice rides with the request the
# same way its deadline does (api/admission.deadline_at): set once around the answer by the
# /ask route, read where exchanges are searched. None means everyone -- the default, and what
# every caller that never sets it (tests, `--ask`, audits) gets.

import contextlib  # noqa: E402
import contextvars  # noqa: E402

_CONSULTED: contextvars.ContextVar[frozenset[str] | None] = contextvars.ContextVar(
    "ask_naren_consulted", default=None)


def normalise(chosen) -> frozenset[str] | None:
    """The request's list as a set of expert keys, or None for everyone (absent or empty)."""
    keys = frozenset(str(k).strip().lower() for k in (chosen or ()) if str(k).strip())
    return keys or None


@contextlib.contextmanager
def consulting(chosen):
    token = _CONSULTED.set(normalise(chosen))
    try:
        yield
    finally:
        _CONSULTED.reset(token)


def consulted() -> frozenset[str] | None:
    return _CONSULTED.get()


def admits(scenario_key: str | None) -> bool:
    """Is a topic (and so its exchanges and playbook) one the CSM chose to consult?"""
    chosen = _CONSULTED.get()
    return chosen is None or expert_of(scenario_key) in chosen


class NothingConsulted(Exception):
    """The CSM's choice left nothing to search: none of the people they ticked has an
    exchange near this situation (or any at all in this Brain). A DECLINE, not a fault --
    every caller below treats an empty ranking as a broken index, so this is raised instead
    and answered by api/answer_flow (bug hunt, 2026-12-02)."""


def nothing_consulted_decline(named: bool = False) -> dict:
    """`named`: the people were named in the question (B4) rather than ticked, so ticking
    more would not help -- asking without naming them would."""
    names = [name_of(k) for k in in_order(consulted() or ())]
    who = join_names(names) if names else "the people you chose"
    advice = ("Ask again without naming them to search the calls you have ticked." if named
              else "Tick more people to search their calls too.")
    return {"outcome": "declined", "reason": "no_close_match",
            "message": (f"Nothing in {who}'s calls is close enough to this situation to answer "
                        f"from. {advice}")}
