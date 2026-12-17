"""The "Product docs" chip (2026-12-18): the service says whether docs are loaded, and a
question may be asked calls only. What a calls-only question does inside the answer path is
pinned in test_ask_naren_composing.py; these pin the HTTP contract."""
import asyncio

import httpx

from ask_naren import api, product_docs


async def _never(situation, thread=()):
    raise AssertionError("never asked")


def _call(app, method, path, **kw):
    async def go():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url="http://t") as c:
            return await c.request(method, path, **kw)
    return asyncio.run(go())


ROSTER = [{"key": "naren", "name": "Naren", "exchanges": 7}]


def test_experts_says_whether_product_docs_are_loaded():
    r = _call(api.build_app(_never, experts=ROSTER, docs_loaded=True), "GET", "/experts")
    assert r.status_code == 200 and r.json() == {"experts": ROSTER, "docs": True}
    r = _call(api.build_app(_never, experts=ROSTER), "GET", "/experts")
    assert r.json() == {"experts": ROSTER, "docs": False}


def test_the_ask_route_carries_the_docs_choice_to_the_answer():
    seen = []

    async def answer(situation, thread=()):
        seen.append(product_docs.wanted())
        return {"outcome": "declined"}
    app = api.build_app(answer)
    for body in ({"situation": "s", "docs": False}, {"situation": "s", "docs": True},
                 {"situation": "s"}, {"situation": "s", "docs": None}):
        assert _call(app, "POST", "/ask", json=body).status_code == 200
    assert seen == [False, True, True, True]


def test_two_questions_at_once_each_keep_their_own_choice():
    # Same event loop, overlapping: the calls-only one must not turn docs off for the other,
    # and after both, nothing in this loop has docs off.
    seen = {}
    both_in = asyncio.Event()
    arrived = []

    async def answer(situation, thread=()):
        arrived.append(situation)
        if len(arrived) == 2:
            both_in.set()
        await both_in.wait()
        seen[situation] = product_docs.wanted()
        return {"outcome": "declined"}
    app = api.build_app(answer)

    async def go():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url="http://t") as c:
            await asyncio.gather(c.post("/ask", json={"situation": "off", "docs": False}),
                                 c.post("/ask", json={"situation": "on"}))
        return product_docs.wanted()
    assert asyncio.run(go()) is True
    assert seen == {"off": False, "on": True}


def test_a_docs_choice_that_is_not_true_or_false_is_a_400_and_never_asked():
    app = api.build_app(_never)
    for bad in ("false", 0, "no", [False]):
        r = _call(app, "POST", "/ask", json={"situation": "s", "docs": bad})
        assert r.status_code == 400, bad
