"""The places that still assumed a Naren-only Brain after Prateek and Paul were added
(the audit of 2026-12-03, `docs/superpowers/plans/2026-12-02-expert-brains-prateek-paul.md`).

Each test names the gap it closes (B1 ... B9)."""
import asyncio

import numpy as np

from ask_naren import answering, composing, experts, retrieval

NAREN_REPLY = "We place the pixel on the thank-you page and test it together."
PRATEEK_REPLY = "Our primary model, I would say 80% of it, is Gemini."


def _mixed_pool():
    pairs = [
        {"pair_id": 1, "trigger_text": "where does the pixel go", "response_text": NAREN_REPLY,
         "call_filename": "naren.txt", "scenario_key": "tracking_pixel"},
        {"pair_id": 2, "trigger_text": "which llm do you use", "response_text": PRATEEK_REPLY,
         "call_filename": "prateek.txt", "scenario_key": "prateek:ai_architecture"},
    ]
    return retrieval.RetrievalPool(pairs, np.array([[1.0, 0.0], [0.0, 1.0]]))


def _naren_pool():
    pairs = [{"pair_id": 1, "trigger_text": "where does the pixel go",
              "response_text": NAREN_REPLY, "call_filename": "naren.txt",
              "scenario_key": "tracking_pixel"}]
    return retrieval.RetrievalPool(pairs, np.array([[1.0, 0.0]]))


class Gateway:
    def __init__(self, *payloads):
        self.payloads, self.calls = list(payloads), []

    async def chat_json(self, prompt, **kwargs):
        self.calls.append(prompt)
        return self.payloads.pop(0), {}


async def _embed(texts):
    return np.array([[0.0, 1.0] if "llm" in t.lower() else [1.0, 0.0] for t in texts])


def _respond(pool, *payloads, message="which LLM do our AI products run on?", consult=None):
    gw = Gateway(*payloads)

    async def go():
        with experts.consulting(consult):
            return await composing.respond(message, (), pool, gw, embed_query=_embed,
                                           label_for=lambda c: c)
    return asyncio.run(go()), gw


OUT = {"kind": "out_of_scope", "searches": [], "question": "", "reply": ""}


# -- B1: the out_of_scope decline ---------------------------------------------------------------

def test_b1_a_naren_only_brain_declines_with_the_text_it_always_had():
    result, gw = _respond(_naren_pool(), OUT)
    assert result == {**answering.decline_without_search(answering.OUT_OF_SCOPE),
                      "intake": result["intake"]}
    assert len(gw.calls) == 1                                  # the plan, nothing else


def test_b1_naren_ticked_alone_is_told_whom_to_tick():
    result, gw = _respond(_mixed_pool(), OUT, consult=["naren"])
    assert result["reason"] == "out_of_scope" and len(gw.calls) == 1
    assert "tick Prateek" in result["message"]
    assert "Rewording" not in result["message"] and "cannot answer" not in result["message"]


def test_b1_with_an_expert_ticked_it_searches_before_declining():
    written = {"declined": False, "answer": "Mostly Gemini.", "quote": PRATEEK_REPLY,
               "cited_call": "prateek.txt", "used_calls": ["prateek.txt"]}
    result, gw = _respond(_mixed_pool(), OUT, written)
    assert result["outcome"] == "answered"
    assert result["citation"]["expert"] == "Prateek"
    assert result["intake"]["plan_kind"] == "out_of_scope"     # the planner's call is kept
    assert len(gw.calls) == 2


def test_b1_the_writer_still_declines_what_really_is_off_topic():
    declined = {"declined": True, "answer": "", "quote": "", "cited_call": "", "used_calls": []}
    result, _ = _respond(_mixed_pool(), OUT, declined, message="a recipe for biryani?")
    assert result["outcome"] == "declined" and result["reason"] == "no_close_match"


def test_b1_everyone_loaded_and_ticked_claims_nothing_about_products():
    msg = answering.out_of_scope_decline(["Naren", "Paul", "Prateek"],
                                         ["Naren", "Paul", "Prateek"])["message"]
    assert "Naren, Paul and Prateek" in msg
    assert "cannot answer" not in msg and "Rewording" not in msg and "tick" not in msg


def test_b1_loaded_people_ignores_the_ticks():
    with experts.consulting(["naren"]):
        assert composing.loaded_people(_mixed_pool()) == ["Naren", "Prateek"]
    assert composing.loaded_people(_naren_pool()) == ["Naren"]


# -- B5: the legacy intake (only live when COMPOSE is off) ------------------------------------

def test_b5_naren_alone_keeps_the_intake_prompt_it_had():
    from ask_naren import intake
    from ask_naren.threads import ThreadTurn
    turn = ThreadTurn(message="m", outcome="declined", reply="r", scenario_key="",
                      pair_id=None, call_filename="")
    for thread in ((), (turn,)):
        assert (intake.build_prompt("q", thread) == intake.build_prompt("q", thread, people=["Naren"])
                == intake.build_prompt("q", thread, people=None))


def test_b5_with_experts_intake_is_told_product_questions_are_on_the_calls():
    from ask_naren import intake
    p = intake.build_prompt("how is the AI interviewer priced?", (),
                            people=["Naren", "Paul", "Prateek"])
    assert p.startswith('You are the intake step of "Ask Naren"')
    assert "Naren, Paul and Prateek" in p and "AI products" in p
    assert "an internal fact about Joveo" not in p
    assert "not about client work or Joveo's products at all" in p


def test_b5_legacy_path_passes_whom_it_consults_and_words_its_decline():
    from ask_naren import intake, responding
    seen = {}

    async def classify(message, gateway, *, thread=(), people=None, **_):
        seen["people"] = people
        return intake.IntakeDecision(intent=intake.OUT_OF_SCOPE, retrieval_query="",
                                     question=""), {}

    async def go(consult):
        with experts.consulting(consult):
            return await responding.respond("q", _mixed_pool(), None, embed_query=_embed,
                                            classify=classify)
    result = asyncio.run(go(["naren"]))
    assert seen["people"] is None and "tick Prateek" in result["message"]
    result = asyncio.run(go(None))
    assert seen["people"] == ["Naren", "Prateek"] and "tick" not in result["message"]


# -- B2: what comes up most, with everyone ticked ---------------------------------------------

def test_b2_each_person_gets_a_fair_share_of_the_list():
    from ask_naren import rendering
    rows = ([{"scenario_key": f"naren_{i}", "support_calls": 100 - i, "call_coverage": 0.05}
             for i in range(10)]
            + [{"scenario_key": f"paul:p{i}", "support_calls": 20 - i, "call_coverage": 0.3}
               for i in range(10)]
            + [{"scenario_key": f"prateek:q{i}", "support_calls": 50 - i,
                "call_coverage": 0.1} for i in range(2)])
    keys = [s["scenario_key"] for s in rendering.frequency(rows, top_n=12)["scenarios"]]
    assert keys[:3] == ["naren_0", "paul:p0", "prateek:q0"]
    who = [experts.expert_of(k) for k in keys]
    # Prateek has only two topics; his slots go to the others, who stay even.
    assert who.count("prateek") == 2 and who.count("naren") == 5 and who.count("paul") == 5
    # Each person's own order is kept.
    assert [k for k in keys if k.startswith("naren")] == [f"naren_{i}" for i in range(5)]


def test_b2_one_expert_ticked_alone_is_ranked_as_before():
    from ask_naren import rendering
    rows = [{"scenario_key": "paul:a", "support_calls": 5, "call_coverage": 0.1},
            {"scenario_key": "paul:b", "support_calls": 9, "call_coverage": 0.2}]
    with experts.consulting(["paul"]):
        out = rendering.frequency(rows)
    assert [s["scenario_key"] for s in out["scenarios"]] == ["paul:b", "paul:a"]


# -- B3: the service says who is loaded --------------------------------------------------------

def test_b3_roster_counts_each_persons_exchanges_naren_first():
    pairs = [{"scenario_key": "paul:a"}, {"scenario_key": "tracking"},
             {"scenario_key": "prateek:b"}, {"scenario_key": "paul:c"}]
    assert experts.roster(pairs) == [
        {"key": "naren", "name": "Naren", "exchanges": 1},
        {"key": "paul", "name": "Paul", "exchanges": 2},
        {"key": "prateek", "name": "Prateek", "exchanges": 1}]


def test_b3_get_experts_reports_the_roster_and_takes_no_slot():
    import httpx
    from ask_naren import api

    async def answer(situation, thread=()):
        raise AssertionError("never asked")

    async def get(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url="http://t") as c:
            return await c.get("/experts")
    roster = [{"key": "naren", "name": "Naren", "exchanges": 7}]
    r = asyncio.run(get(api.build_app(answer, experts=roster)))
    assert r.status_code == 200 and r.json() == {"experts": roster, "docs": False}
    r = asyncio.run(get(api.build_app(answer)))
    assert r.status_code == 404 and r.json() == {"status": "not_configured"}


def test_b3_verify_reports_answerable_pairs_per_expert():
    from ask_naren import verification

    class Store:
        async def fetch(self, sql):
            if "current_user" in sql:
                return [("u", "d", "on", "0.7")]
            if "kb_pairs" in sql:
                return [(2, 2, 2, 2, 2)]
            if "vector_dims" in sql:
                return [(3, 3)]
            return []

        async def unretrievable(self, pairs):
            return [], []

        async def stored_vectors(self, ids):
            return {str(i): [1, 0, 0] for i in ids}

        async def search(self, vector, k):
            return [("1", 1.0)]
    pairs = [{"pair_id": 1, "scenario_key": "tracking"}, {"pair_id": 2, "scenario_key": "paul:x"}]
    _ok, report = asyncio.run(verification.verify_pgvector(Store(), pairs, database="d",
                                                           expected_dims=3, sample=0))
    assert report["answerable_pairs_by_expert"] == {"naren": 1, "paul": 1}


# -- B4: naming a person narrows the question to them ------------------------------------------

def test_b4_the_planner_offers_the_field_only_when_several_people_are_loaded():
    assert "experts" not in composing.plan_schema(["Naren"])["schema"]["properties"]
    schema = composing.plan_schema(["Naren", "Prateek"])["schema"]
    assert schema["properties"]["experts"]["items"]["enum"] == ["Naren", "Prateek"]
    assert "experts" in schema["required"]
    assert "`experts`" in composing.build_plan_prompt("q", (), ["Naren"], ["Naren", "Prateek"])
    assert "`experts`" not in composing.build_plan_prompt("q", (), ["Naren"], ["Naren"])


def test_b4_a_named_expert_is_searched_alone_even_when_only_naren_is_ticked():
    plan = {"kind": "situation", "searches": ["where does the pixel go"], "question": "",
            "reply": "", "experts": ["Prateek"]}
    written = {"declined": False, "answer": "Gemini, mostly.", "quote": PRATEEK_REPLY,
               "cited_call": "prateek.txt", "used_calls": []}
    result, gw = _respond(_mixed_pool(), plan, written, message="how would Prateek put it?",
                          consult=["naren"])
    assert result["outcome"] == "answered" and result["citation"]["expert"] == "Prateek"
    assert NAREN_REPLY not in gw.calls[1]               # Naren's exchange was not searched


def test_b4_narens_name_alone_narrows_nothing():
    pool = _mixed_pool()
    msg = "How would Naren, Paul and Prateek handle it?"
    assert composing.named_in_question({"experts": ["Naren"]}, pool, msg) is None
    assert composing.named_in_question({"experts": []}, pool, msg) is None
    assert composing.named_in_question({"experts": ["Paul"]}, pool, msg) is None  # not loaded
    assert composing.named_in_question({"experts": ["Naren", "Prateek"]}, pool, msg) == {
        "naren", "prateek"}


def test_b4_a_name_counts_only_when_this_message_says_it():
    pool = _mixed_pool()
    assert composing.named_in_question({"experts": ["Prateek"]}, pool,
                                       "and what about pricing?") is None
    assert composing.named_in_question({"experts": ["Prateek"]}, pool,
                                       "what would prateek say?") == {"prateek"}


def test_b4_a_writer_decline_for_a_named_person_says_naming_overrode_the_ticks():
    plan = {"kind": "situation", "searches": ["which llm"], "question": "", "reply": "",
            "experts": ["Prateek"]}
    declined = {"declined": True, "answer": "", "quote": "", "cited_call": "", "used_calls": []}
    result, _ = _respond(_mixed_pool(), plan, declined, message="how would Prateek do it?",
                         consult=["naren"])
    assert result["reason"] == "no_close_match"
    assert result["message"].endswith(composing.NAMED_ADVICE)


def test_a_rework_carries_nothing_from_someone_no_longer_consulted():
    from ask_naren.threads import ThreadTurn
    turn = ThreadTurn(message="m", outcome="answered", reply="r",
                      scenario_key="prateek:ai_architecture", pair_id=2,
                      call_filename="prateek.txt")
    pool = _mixed_pool()
    with experts.consulting(["naren"]):
        assert composing.carried_material((turn,), pool) == ([], [])
    pairs, _ = composing.carried_material((turn,), pool)
    assert [p["pair_id"] for p in pairs] == [2]


def test_b4_what_does_prateek_cover_lists_only_his_topics():
    plan = {"kind": "topics", "searches": [], "question": "", "reply": "",
            "experts": ["Prateek"]}
    gw = Gateway(plan)
    rows = [{"scenario_key": "tracking_pixel"}, {"scenario_key": "prateek:ai_architecture"}]
    result = asyncio.run(composing.respond("what does Prateek cover?", (), _mixed_pool(), gw,
                                           embed_query=_embed, label_for=lambda c: c,
                                           scenarios_for=lambda: rows))
    assert [s["scenario_key"] for s in result["scenarios"]] == ["prateek:ai_architecture"]


def test_b4_nothing_close_for_a_named_person_says_to_ask_without_naming():
    pool = retrieval.RetrievalPool(
        [{"pair_id": 1, "trigger_text": "t", "response_text": NAREN_REPLY,
          "call_filename": "n.txt", "scenario_key": "tracking_pixel"},
         {"pair_id": 2, "trigger_text": "t", "response_text": "x", "call_filename": "p.txt",
          "scenario_key": "paul:other"}],
        np.array([[1.0, 0.0], [0.0, 1.0]]))
    plan = {"kind": "situation", "searches": ["s"], "question": "", "reply": "",
            "experts": ["Prateek", "Paul"]}

    class Empty:
        pairs = pool.pairs

        async def topk(self, *_a, **_k):
            raise experts.NothingConsulted()
    result, _ = _respond(Empty(), plan, message="how would Prateek or Paul handle it?")
    assert result["reason"] == "no_close_match"
    assert "Paul's calls" in result["message"] and "without naming" in result["message"]


# -- B7: call labels for experts' calls ---------------------------------------------------------

def test_b7_an_experts_people_named_call_reads_as_its_account():
    from ask_naren import citations
    call = "20250212_patrick_york_and_craig_fisher_1a2b3c4d.txt"
    index = {call: "Avature"}
    assert citations.resolve_label(call, index) == "Patrick York And Craig Fisher · 12 February 2025"
    assert (citations.resolve_label(call, index, account_first=True)
            == "Avature · Patrick York And Craig Fisher · 12 February 2025")
    # No account recorded, or the filename already names one: unchanged.
    assert citations.resolve_label(call, {}, account_first=True) == citations.resolve_label(call)
    named = "20240603_lhh_joveo_connect_session_2_7c90136e.txt"
    assert (citations.resolve_label(named, {named: "Other"}, account_first=True)
            == citations.resolve_label(named))


# -- B9: wording ------------------------------------------------------------------------------

def test_b9_a_decline_after_searching_everyone_names_everyone():
    declined = {"declined": True, "answer": "", "quote": "", "cited_call": "", "used_calls": []}
    plan = {"kind": "situation", "searches": ["where does the pixel go"], "question": "",
            "reply": ""}
    result, _ = _respond(_mixed_pool(), plan, declined, message="pixel?")
    assert "Naren and Prateek's calls" in result["message"]
    assert "No close match in Naren's calls" not in result["message"]
    result, _ = _respond(_naren_pool(), plan, declined, message="pixel?")
    assert result["message"] == answering._MESSAGES[answering.NO_CLOSE_MATCH]


def test_b9_the_conversation_fallback_names_whom_it_answers_from():
    assert composing.conversation_fallback(["Naren"]) == composing.CONVERSATION_FALLBACK
    assert "Naren and Paul handled it on their calls" in composing.conversation_fallback(
        ["Naren", "Paul"])
