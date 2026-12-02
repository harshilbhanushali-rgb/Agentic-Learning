"""Whose words an exchange is, once a Brain holds more than Naren (2026-12-02).

The guarantees: a prompt built only from Naren's exchanges is byte-identical to before (so
adding an expert cannot move an all-Naren answer), and another expert's words are never
labelled as Naren's."""
from ask_naren import answering, composing, experts, rendering

NAREN_PAIR = {"pair_id": 1, "scenario_key": "tracking_pixel", "trigger_text": "client t",
              "response_text": "naren r", "call_filename": "n.txt"}
PRATEEK_PAIR = {"pair_id": 2, "scenario_key": "prateek:talent_crm_search",
                "trigger_text": "client t2", "response_text": "prateek r", "call_filename": "p.txt"}


def test_expert_is_read_off_the_topic_prefix():
    assert experts.expert_of("tracking_pixel") == "naren"
    assert experts.speaker("prateek:talent_crm_search") == "Prateek"
    assert experts.topic_slug("prateek:talent_crm_search") == "talent_crm_search"
    assert experts.topic_slug("tracking_pixel") == "tracking_pixel"


def test_an_all_naren_writer_prompt_mentions_no_one_else():
    prompt = composing.build_write_prompt("q", [], ["s"], [NAREN_PAIR], [], lambda c: c)
    assert "Naren replied: naren r" in prompt
    assert "senior people" not in prompt and "someone" not in prompt


def test_another_experts_exchange_is_named_as_theirs_in_every_live_prompt():
    w = composing.build_write_prompt("q", [], ["s"], [NAREN_PAIR, PRATEEK_PAIR], [], lambda c: c)
    assert "Prateek replied: prateek r" in w and "Naren replied: naren r" in w
    assert "Prateek" in w.splitlines()[0]
    for prompt in (answering.build_prompt("s", PRATEEK_PAIR),
                   answering.build_candidates_prompt("s", [PRATEEK_PAIR]),
                   answering.build_conversation_prompt(
                       answering.Conversation("m", ()), [PRATEEK_PAIR]),
                   answering.build_follow_up_prompt("m", (), PRATEEK_PAIR),
                   answering.build_contrast_prompt("c", "r", PRATEEK_PAIR)):
        assert "Prateek replied: prateek r" in prompt
        assert "Naren replied" not in prompt and "Naren's own calls" not in prompt


def test_a_mixed_shortlist_names_each_reply_by_its_speaker():
    p = answering.build_candidates_prompt("s", [NAREN_PAIR, PRATEEK_PAIR])
    assert "Naren replied: naren r" in p and "Prateek replied: prateek r" in p
    assert "Naren's own calls" not in p


def test_a_procedure_for_another_experts_play_is_theirs():
    pb = {"situation_signature": "x", "arc": [], "key_moves": [
        {"name": "m", "criterion": "c", "evidence": [{"quote": "q", "call": "p.txt"}]}]}
    p = answering.build_procedure_prompt("how", "prateek:talent_crm_search", pb)
    assert "Prateek said: q" in p and "Naren said" not in p


def test_citations_carry_the_speaker():
    assert answering._citation(PRATEEK_PAIR, lambda c: c)["expert"] == "Prateek"
    assert answering._citation(NAREN_PAIR, lambda c: c)["expert"] == "Naren"


def test_most_common_situations_follow_whom_the_csm_consults():
    rows = [{"scenario_key": "tracking_pixel", "support_calls": 30, "call_coverage": 0.03},
            {"scenario_key": "ats_setup", "support_calls": 50, "call_coverage": 0.05},
            {"scenario_key": "paul:knockouts", "support_calls": 9, "call_coverage": 0.15}]
    with experts.consulting(["naren"]):
        out = rendering.frequency(rows)
    assert [s["scenario_key"] for s in out["scenarios"]] == ["ats_setup", "tracking_pixel"]
    assert "Naren's recorded calls" in out["basis"]            # unchanged for Naren alone
    out = rendering.frequency(rows)                    # everyone: each person's list in turn
    assert [s["scenario_key"] for s in out["scenarios"]] == ["ats_setup", "paul:knockouts",
                                                              "tracking_pixel"]
    assert "Naren and Paul" in out["basis"]


def test_topic_list_shows_only_whom_the_csm_consults():
    rows = [{"scenario_key": "tracking_pixel"}, {"scenario_key": "prateek:crm"}]
    with experts.consulting(["prateek"]):
        out = rendering.discovery(rows)
    assert [s["scenario_key"] for s in out["scenarios"]] == ["prateek:crm"]


def test_consulting_nobody_means_everyone():
    assert experts.normalise([]) is None and experts.normalise(None) is None
    assert experts.normalise([" Paul ", "naren"]) == frozenset({"paul", "naren"})


def _pool(store=None):
    import numpy as np
    from ask_naren.retrieval import RetrievalPool
    pairs = [{"pair_id": 1, "scenario_key": "tracking", "trigger_text": "a", "response_text": "x",
              "call_filename": "n.txt"},
             {"pair_id": 2, "scenario_key": "paul:knockouts", "trigger_text": "b",
              "response_text": "y", "call_filename": "p.txt"}]
    if store is not None:
        return RetrievalPool(pairs, store=store)
    vecs = np.array([[1.0, 0.0], [0.6, 0.8]], dtype=np.float32)   # Naren's is the closer one
    return RetrievalPool(pairs, vecs)


def test_a_chosen_expert_is_found_even_when_naren_is_closer():
    import asyncio
    import numpy as np
    pool = _pool()
    q = np.array([1.0, 0.0], dtype=np.float32)
    assert [m.pair["pair_id"] for m in asyncio.run(pool.topk(q, 1))] == [1]
    with experts.consulting(["paul"]):
        assert [m.pair["pair_id"] for m in asyncio.run(pool.topk(q, 1))] == [2]
    with experts.consulting(["prateek"]):                 # nobody of theirs in this pool
        import pytest
        with pytest.raises(experts.NothingConsulted):
            asyncio.run(pool.topk(q, 1))


def test_the_narrowing_goes_into_a_topic_filtering_store():
    import asyncio
    import numpy as np
    seen = {}

    class Store:
        FILTERS_BY_SCENARIO = True

        async def search(self, q, top_k, scenario_keys=None):
            seen["keys"] = scenario_keys
            return [("2", 0.5)]
    pool = _pool(Store())
    with experts.consulting(["paul"]):
        asyncio.run(pool.topk(np.array([1.0, 0.0]), 1))
    assert seen["keys"] == ["paul:knockouts"]


def test_the_ask_route_carries_the_choice_to_the_answer():
    import asyncio
    import httpx
    from ask_naren import api
    seen = {}

    async def answer(situation, thread=()):
        seen["consulted"] = experts.consulted()
        return {"outcome": "declined"}
    app = api.build_app(answer)

    async def go(body):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url="http://t") as c:
            return (await c.post("/ask", json=body)).status_code
    assert asyncio.run(go({"situation": "s", "experts": ["prateek", "paul"]})) == 200
    assert seen["consulted"] == frozenset({"prateek", "paul"})
    assert asyncio.run(go({"situation": "s"})) == 200 and seen["consulted"] is None


def test_ticking_only_people_with_nothing_close_is_a_decline_not_a_fault():
    import asyncio
    import httpx
    import numpy as np
    from ask_naren import api
    pool = _pool()

    async def answer(situation, thread=()):
        await pool.topk(np.array([1.0, 0.0], dtype=np.float32), 1)   # Prateek: nothing here
        return {"outcome": "answered"}
    app = api.build_app(answer)

    async def go():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url="http://t") as c:
            return await c.post("/ask", json={"situation": "s", "experts": ["prateek"]})
    r = asyncio.run(go())
    assert r.status_code == 200
    body = r.json()
    assert body["outcome"] == "declined" and body["reason"] == "no_close_match"
    assert "Prateek's calls" in body["message"]


def test_the_planner_is_told_whose_calls_it_searches():
    naren_only = composing.build_plan_prompt("q", [])
    assert naren_only == composing.build_plan_prompt("q", [], ["Naren"])
    assert "Naren's real recorded client calls" in naren_only
    mixed = composing.build_plan_prompt("q", [], ["Naren", "Paul", "Prateek"])
    assert "Naren, Paul and Prateek" in mixed and "AI products" in mixed
    assert "Naren's calls" not in mixed
    only = composing.build_plan_prompt("q", [], ["Prateek"])
    assert "Prateek is mostly" in only and "most experienced CSM" not in only


def test_whose_calls_follow_the_pool_and_the_ticks():
    class Pool:
        pairs = [{"scenario_key": "tracking"}, {"scenario_key": "paul:knockouts"},
                 {"scenario_key": "prateek:crm"}]
    assert composing.consulted_people(Pool()) == ["Naren", "Paul", "Prateek"]
    with experts.consulting(["prateek"]):
        assert composing.consulted_people(Pool()) == ["Prateek"]

    class NarenPool:
        pairs = [{"scenario_key": "tracking"}]
    assert composing.consulted_people(NarenPool()) == ["Naren"]
