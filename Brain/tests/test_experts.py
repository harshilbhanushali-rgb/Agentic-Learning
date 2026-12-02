"""The expert registry (experts.yaml): who the Brain learns from, and where their calls live.

Naren's entry must resolve to exactly what the pipeline used before the registry existed --
his corpus folders, his speaker name, no topic-key prefix -- so a run with `--expert naren`
(or with no --expert at all) is today's run.
"""
import pytest

from shared import experts


def test_naren_resolves_to_todays_pipeline():
    naren = experts.get("naren")
    assert naren.name == "Naren Shankar"
    assert naren.speaker_name == "Naren Shankar"
    assert naren.email == "naren@joveo.com"
    assert naren.corpus_dirs == ("recordings", "recordings_pull_keep")
    assert naren.scenario_prefix == ""          # his topic keys stay exactly as they are


def test_new_experts_live_under_recordings_experts_and_prefix_their_topics():
    for key in ("prateek", "paul"):
        e = experts.get(key)
        assert e.corpus_dirs == (f"recordings_experts/{key}",)
        assert e.pull_dir == f"recordings_experts/{key}_pull"
        assert e.scenario_prefix == f"{key}:"


def test_speaker_names_are_avomas_spelling():
    # The parser matches the transcript's speaker line against this name. Measured from
    # Avoma's attendee records on 2026-12-02.
    assert experts.get("prateek").speaker_name == "Prateek Mishra"
    assert experts.get("paul").speaker_name == "Paul Bacon"


def test_unknown_expert_is_refused_not_defaulted():
    with pytest.raises(KeyError, match="nobody"):
        experts.get("nobody")


def test_keys_emails_and_prefixes_are_unique():
    all_ = experts.all_experts()
    assert len({e.key for e in all_}) == len(all_)
    assert len({e.email for e in all_}) == len(all_)
    prefixes = [e.scenario_prefix for e in all_ if e.scenario_prefix]
    assert len(set(prefixes)) == len(prefixes)


def test_a_new_experts_folder_never_overlaps_naren_or_the_csm_corpus(tmp_path):
    naren_dirs = set(experts.get("naren").corpus_dirs)
    for e in experts.all_experts():
        if e.key == "naren":
            continue
        for d in (*e.corpus_dirs, e.pull_dir):
            assert d not in naren_dirs
            assert not d.startswith("csm_recordings")


def test_scenario_key_prefixing():
    assert experts.get("prateek").scenario_key("chatbot_setup") == "prateek:chatbot_setup"
    assert experts.get("naren").scenario_key("chatbot_setup") == "chatbot_setup"


def test_a_malformed_registry_fails_loudly(tmp_path):
    bad = tmp_path / "experts.yaml"
    bad.write_text("experts:\n  x:\n    name: X\n", encoding="utf-8")
    with pytest.raises(ValueError, match="missing"):
        experts.load(bad)
