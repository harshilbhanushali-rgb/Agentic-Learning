from preprocessing.transcript_parser import Turn, SpeakerRole
from v1.layer_b import extract_pairs


def _turn(idx, role, text, call_id="c1"):
    return Turn(index=idx, speaker_raw="X", role=role, text=text, call_id=call_id)


def test_basic_client_naren_pair():
    turns = [
        _turn(0, SpeakerRole.CLIENT, "What is your standard pricing structure for enterprise clients?"),
        _turn(1, SpeakerRole.NAREN,  "We price based on a CPApply model calculated per qualified candidate application."),
    ]
    pairs = extract_pairs(turns, db_call_id=1)
    assert len(pairs) == 1
    assert pairs[0]["trigger_text"] == "What is your standard pricing structure for enterprise clients?"
    assert "CPApply" in pairs[0]["response_text"]


def test_joveo_other_interjection_skipped():
    turns = [
        _turn(0, SpeakerRole.CLIENT,      "How exactly does your monthly billing cycle work for large accounts?"),
        _turn(1, SpeakerRole.NAREN,       "We bill monthly based on total qualified candidate volume delivered."),
        _turn(2, SpeakerRole.JOVEO_OTHER, "Right, exactly."),
        _turn(3, SpeakerRole.NAREN,       "And there are absolutely no additional setup fees involved either."),
        _turn(4, SpeakerRole.CLIENT,      "OK thanks."),
    ]
    pairs = extract_pairs(turns, db_call_id=1)
    assert len(pairs) == 1
    assert "monthly" in pairs[0]["response_text"]
    assert "setup fees" in pairs[0]["response_text"]


def test_no_naren_response_no_pair():
    turns = [
        _turn(0, SpeakerRole.CLIENT,      "Question?"),
        _turn(1, SpeakerRole.JOVEO_OTHER, "Not Naren."),
        _turn(2, SpeakerRole.CLIENT,      "Another question?"),
    ]
    pairs = extract_pairs(turns, db_call_id=1)
    assert len(pairs) == 0


def test_multi_consecutive_naren_turns_joined():
    turns = [
        _turn(0, SpeakerRole.CLIENT, "Could you explain in more detail exactly what Joveo actually does for employers?"),
        _turn(1, SpeakerRole.NAREN,  "Joveo is a leading programmatic recruitment advertising platform for employers."),
        _turn(2, SpeakerRole.NAREN,  "We work with 2000+ different job board publishers across many industries."),
        _turn(3, SpeakerRole.NAREN,  "And we continuously optimize campaign budgets in real time automatically."),
    ]
    pairs = extract_pairs(turns, db_call_id=1)
    assert len(pairs) == 1
    assert "2000+" in pairs[0]["response_text"]
    assert "real time" in pairs[0]["response_text"]


# --- Backchannel bridging (BRAIN_BRIDGE_BACKCHANNELS=1, off by default) -------------------
# A short client acknowledgement ("Yeah.") mid-reply used to end Naren's response, so the
# rest of what he said -- often the reason behind the advice -- landed in no pair at all.

_Q = "Indeed is not getting us enough nurse applicants for our hospital locations."
_A1 = "First we spread the budget across additional job boards, especially nursing specific publishers."
_A2 = "And the reason that works is we track funnel drop offs and optimize toward interviews."


def _bridge_case(middle):
    return [
        _turn(0, SpeakerRole.CLIENT, _Q),
        _turn(1, SpeakerRole.NAREN, _A1),
        _turn(2, SpeakerRole.CLIENT, middle),
        _turn(3, SpeakerRole.NAREN, _A2),
    ]


def test_backchannel_ends_reply_when_switch_off(monkeypatch):
    monkeypatch.delenv("BRAIN_BRIDGE_BACKCHANNELS", raising=False)
    pairs = extract_pairs(_bridge_case("Yeah."), db_call_id=1)
    assert len(pairs) == 1
    assert pairs[0]["response_text"] == _A1


def test_backchannel_bridged_when_switch_on(monkeypatch):
    monkeypatch.setenv("BRAIN_BRIDGE_BACKCHANNELS", "1")
    for middle in ("Yeah.", "Okay, got it.", "Mm-hmm", "Right, makes sense."):
        pairs = extract_pairs(_bridge_case(middle), db_call_id=1)
        assert len(pairs) == 1, middle
        assert pairs[0]["response_text"] == f"{_A1} {_A2}", middle
        assert middle not in pairs[0]["response_text"]


def test_short_question_is_not_a_backchannel(monkeypatch):
    monkeypatch.setenv("BRAIN_BRIDGE_BACKCHANNELS", "1")
    pairs = extract_pairs(_bridge_case("What about Indeed?"), db_call_id=1)
    assert pairs[0]["response_text"] == _A1


def test_four_word_line_is_not_a_backchannel(monkeypatch):
    monkeypatch.setenv("BRAIN_BRIDGE_BACKCHANNELS", "1")
    pairs = extract_pairs(_bridge_case("Yeah that makes sense."), db_call_id=1)
    assert pairs[0]["response_text"] == _A1


def test_substantive_question_after_backchannel_starts_its_own_pair(monkeypatch):
    monkeypatch.setenv("BRAIN_BRIDGE_BACKCHANNELS", "1")
    q2 = "How long does it usually take before the new job boards start sending applicants?"
    a2 = "Usually within the first two weeks the additional publishers ramp up their traffic."
    turns = [
        _turn(0, SpeakerRole.CLIENT, _Q),
        _turn(1, SpeakerRole.NAREN, _A1),
        _turn(2, SpeakerRole.CLIENT, "Okay."),
        _turn(3, SpeakerRole.CLIENT, q2),
        _turn(4, SpeakerRole.NAREN, a2),
    ]
    pairs = extract_pairs(turns, db_call_id=1)
    assert [(p["trigger_text"], p["response_text"]) for p in pairs] == [(_Q, _A1), (q2, a2)]


def test_trailing_backchannel_leaves_reply_unchanged(monkeypatch):
    monkeypatch.setenv("BRAIN_BRIDGE_BACKCHANNELS", "1")
    turns = _bridge_case("Yeah.")[:3]
    pairs = extract_pairs(turns, db_call_id=1)
    assert len(pairs) == 1
    assert pairs[0]["response_text"] == _A1
