"""Whether the CSM wants product docs searched for the question being answered (2026-12-18).

The site's "Product docs" chip turns Joveo's product docs (ADR 0020) off for one question. The
choice rides with the request the same way whom to consult does (`experts.consulting`): set
once around the answer by the /ask route, read where the answer path decides to search docs.
On is the default, and what every caller that never sets it (tests, `--ask`, audits) gets.

It can only turn docs OFF. A service without docs loaded has nothing to turn on, so a
question asked "with docs" there is answered from calls alone, exactly as before.
"""
from __future__ import annotations

import contextlib
import contextvars

_WANTED: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "ask_naren_docs_wanted", default=True)


@contextlib.contextmanager
def choosing(wanted: bool | None):
    """`wanted` as the request sent it: False is calls only; None (absent) or True is docs."""
    token = _WANTED.set(wanted is not False)
    try:
        yield
    finally:
        _WANTED.reset(token)


def wanted() -> bool:
    return _WANTED.get()


def for_this_question(docs):
    """The loaded docs index, or None when this question was asked calls only."""
    return docs if wanted() else None
