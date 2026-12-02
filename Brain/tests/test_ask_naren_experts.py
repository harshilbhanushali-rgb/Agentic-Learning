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


def test_most_common_situations_ranks_narens_topics_only():
    out = rendering.frequency([
        {"scenario_key": "tracking_pixel", "support_calls": 3},
        {"scenario_key": "prateek:talent_crm_search", "support_calls": 99}])
    assert [s["scenario_key"] for s in out["scenarios"]] == ["tracking_pixel"]
