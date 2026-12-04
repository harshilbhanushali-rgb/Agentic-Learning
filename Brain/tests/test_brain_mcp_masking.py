"""Client names must not leave the Brain MCP by default (brain_mcp/masking.py).

Every name, company and address here is MADE UP. Never copy a real attendee or client from a
transcript into this file: the repository is public.
"""
from brain_mcp.masking import Masker, NameLists, registrable_label

DICTIONARY = frozenset({"summit", "will", "mark", "watermark", "the", "source"})


def _masker() -> Masker:
    names = NameLists()
    names.add_speaker("Roe, Jane", "jane.roe@acmeco.com", False)
    names.add_speaker("kim.vasquez", "kim.vasquez@globexhire.com", False)
    names.add_speaker("Will Turner", "will@talent.summit.com", False)
    names.add_speaker("Naren Shankar", "naren@joveo.com", True)
    names.add_speaker("Asha Rao", "asha@joveo.com", False)  # a Joveo address
    names.add_speaker("Sam Okafor", "sam.okafor@gmail.com", False)
    names.add_filename("20250409_summit_joveo_weekly_touchpoint_55861307.txt")
    return Masker(names, DICTIONARY)


def test_registrable_label():
    assert registrable_label("talent.summit.com") == "summit"
    assert registrable_label("example.co.uk") == "example"
    assert registrable_label("localhost") is None


def test_hides_emails_domains_companies_and_people():
    m = _masker()
    out = m.text("Jane from ACMECO emailed jane.roe@acmeco.com; see acmeco.com and Globexhire.")
    assert "Jane" not in out and "ACMECO" not in out and "acmeco" not in out.lower()
    assert "[email]" in out and "[client]" in out and "[name]" in out


def test_everyday_word_company_hidden_only_when_capitalised():
    m = _masker()
    assert m.text("Summit wants UTM source tracking") == "[client] wants UTM source tracking"
    assert m.text("we reached the summit of the budget") == "we reached the summit of the budget"


def test_person_name_that_is_an_everyday_word_is_left_alone():
    m = _masker()
    # "Will" is a client's first name AND a common word: readability wins for people.
    assert m.text("Will that work?") == "Will that work?"
    assert "Turner" not in m.text("Turner said yes")


def test_experts_and_joveo_kept_but_joveo_staff_hidden():
    m = _masker()
    # A course names only the experts; a colleague is a person like any other.
    assert m.text("Naren, Prateek and Asha from Joveo") == "Naren, Prateek and [name] from Joveo"


def test_the_net_hides_a_capitalised_word_that_is_not_ordinary():
    m = Masker(NameLists(), frozenset({"we", "asked", "about", "the", "feed", "said", "yes"}))
    # "Delphine" is on no list: it is caught because it is not an ordinary word.
    assert m.text("we asked Delphine about the feed") == "we asked [name] about the feed"


def test_contractions_and_plural_acronyms_are_not_names():
    m = Masker(NameLists(), frozenset({"we", "need", "the", "and", "ready", "are"}))
    assert m.text("I'm sure we need the IDs and URLs") == "I'm sure we need the IDs and URLs"


def test_call_filenames_become_dated_placeholders():
    m = Masker(NameLists(), frozenset({"see", "call"}))
    assert m.text("see 20240625_globex_joveo_weekly_sync_ab12cd34") == "see [call 2024-06-25]"


def test_underscored_words_are_judged_separately():
    m = Masker(NameLists(), frozenset({"we", "put", "it", "as"}))
    assert m.text("we put it as Jovio_indeed") == "we put it as Jovio_indeed"


def test_casing_counts_only_mid_sentence_words():
    from brain_mcp.masking import Casing
    c = Casing()
    for _ in range(3):
        c.add_text("Hello there. We asked Delphine and the team. Hello again, we spoke to Delphine.")
    assert "delphine" in c.names()           # capitalised mid-sentence, never lowercase
    assert "hello" not in c.names()          # capitalised only at the start of a sentence
    assert "team" in c.ordinary()


def test_free_mail_domain_is_not_a_company():
    m = _masker()
    assert m.text("Gmail is down") == "Gmail is down"


def test_filename_account_hidden_even_between_underscores():
    m = _masker()
    assert "summit" not in m.text("20250409_summit_joveo_weekly_touchpoint").lower()
    assert "[client]" in m.text("Summit asked for a report")


def test_inside_a_longer_word_is_untouched():
    m = _masker()
    assert m.text("the watermark stays") == "the watermark stays"


def test_industry_names_stay_even_when_they_attended_a_call():
    names = NameLists()
    names.add_speaker("Pat Lee", "pat@indeed.com", False)
    names.add_speaker("Sam Roy", "sam@workday.com", False)
    names.add_speaker("Ann Fox", "ann@initechlogistics.com", False)
    m = Masker(names, frozenset({"indeed"}))
    out = m.text("We put it as Jovio_indeed and Indeed, synced from Workday, for Initechlogistics.")
    assert "Jovio_indeed" in out and "Indeed" in out and "Workday" in out
    assert "Initechlogistics" not in out


def test_situation_keys_survive_a_client_sharing_a_word():
    names = NameLists()
    names.add_filename("20250101_review_joveo_kickoff_abc12345.txt")  # a client named Review
    names.keep.update({"contract", "sow", "and", "legal", "review", "coordination"})
    m = Masker(names, frozenset({"review"}))
    key = "contract_sow_and_legal_review_coordination"
    assert m.text(key) == key


def test_everyday_company_hidden_only_inside_dated_filenames():
    m = _masker()  # "summit" is an everyday word here
    assert m.text("annual_summit_coverage") == "annual_summit_coverage"
    assert "summit" not in m.text("call 20250409_summit_joveo_weekly_55861307").lower()


def test_obj_masks_nested_strings():
    m = _masker()
    out = m.obj({"account": "acmeco.com", "evidence": [{"quote": "Jane asked", "n": 3}]})
    assert out == {"account": "[client]", "evidence": [{"quote": "[name] asked", "n": 3}]}


def test_obj_masks_keys_tuples_and_bytes():
    m = _masker()
    assert m.obj({"Jane": ("ACMECO", b"\x00\xff")}) == {"[name]": ["[client]", "<2 bytes>"]}


def test_names_in_any_case_and_any_script():
    names = NameLists()
    names.add_speaker("Ryan McAllister", "ryan.mcallister@acmeco.com", False)
    names.add_speaker("Hans Müller", "hans@beispielfirma.de", False)
    m = Masker(names, frozenset())
    out = m.text("McAllister, RYAN and Hans Müller agreed")
    assert "McAllister" not in out and "RYAN" not in out and "Müller" not in out


def test_unknown_domains_hidden_but_industry_and_joveo_kept():
    m = Masker(NameLists(), frozenset())
    out = m.text("send it to acme-staffing.co.uk, not indeed.com or ask-naren.prod.joveo.com")
    assert "acme-staffing" not in out and "indeed.com" in out and "joveo.com" in out


def test_joveo_for_filename_and_database_domains():
    names = NameLists()
    names.add_filename("20240808_joveo_for_globex_onboarding_call_1_6ab9731d.txt")
    names.add_domain("initechlogistics.com")
    m = Masker(names, frozenset())
    assert m.text("globex asked Initechlogistics") == "[client] asked [client]"


# -- fixes from the 2026-12-04 bug hunt on the rewrite (all names made up) --------------------

def _plain(everyday=("we", "asked", "about", "it", "visit", "and", "said", "the", "see")):
    return Masker(NameLists(), frozenset(everyday))


def test_apostrophe_prefixed_surnames_are_hidden():
    names = NameLists()
    names.add_person("Priya D'Souza")
    m = Masker(names, frozenset({"we", "asked", "about", "it", "o'clock"}))
    assert m.text("We asked D'Souza about it") == "We asked [name] about it"
    assert m.text("we asked O'Branagan about it") == "we asked [name] about it"   # the net
    assert m.text("we asked about it at five o'clock") == "we asked about it at five o'clock"


def test_client_subdomain_on_a_kept_vendor_host_is_hidden():
    m = _plain()
    assert m.text("visit zorbex.taleo.net") == "visit [client].taleo.net"
    assert m.text("visit careers.icims.com") == "visit careers.icims.com"
    assert m.text("see boards.greenhouse.io/zorbex") == "see boards.greenhouse.io/[client]"


def test_more_domain_endings_are_hidden():
    out = _plain().text("visit zorbexu.edu and zorbex.gov and zorbexco.info")
    assert "zorbex" not in out


def test_mid_sentence_surname_built_from_an_ordinary_word_is_hidden():
    m = Masker(NameLists(), frozenset({"we", "asked", "and", "brown", "sander", "dismiss"}))
    assert m.text("we asked Browning and Sanders") == "we asked [name] and [name]"
    # ...but a sentence-initial inflected word is still rescued
    assert m.text("Dismissing it.") == "Dismissing it."


def test_known_attendee_with_a_dictionary_name_is_hidden():
    names = NameLists()
    names.add_speaker("Hazel Quill", "hazel@zorbex.com", False)
    # "hazel" is a dictionary word but the transcripts never use it in lowercase
    m = Masker(names, frozenset({"we", "asked", "hazel"}), spoken=frozenset({"we", "asked"}))
    assert m.text("we asked Hazel") == "we asked [name]"


def test_hyphenated_and_spaced_filenames_name_their_client():
    names = NameLists()
    names.add_filename("20240625-zorbexia-joveo-call.txt")
    m = Masker(names, frozenset({"the", "call", "said"}))
    assert m.text("the zorbexia call") == "the [client] call"
    assert m.text("see 20240625-zorbexia-joveo-call") == "see [call 2024-06-25]"


def test_known_company_in_capitals_is_hidden():
    names = NameLists()
    names.add_domain("target.com")
    m = Masker(names, frozenset({"target", "said", "our"}))
    assert m.text("TARGET said") == "[client] said"
    assert m.text("our target said") == "our target said"


def test_damaged_cache_and_sidecars_do_not_crash(tmp_path):
    from brain_mcp.masking import from_corpus
    corpus = tmp_path / "rec"
    corpus.mkdir()
    (corpus / "a.txt").write_text("Speaker One\nhello there\n\nSpeaker Two\nhi again\n")
    (corpus / "a.speakers.json").write_text("[]")
    (corpus / "b.speakers.json").write_text('{"speakers": ["Jane Roe", null, 3]}')
    cache = tmp_path / "cache.json"
    for junk in ("[]", "null", "123", '{"fingerprint": "x", "ordinary": 5}'):
        cache.write_text(junk)
        from_corpus([corpus], dictionary=frozenset(), cache=cache).text("Jane Roe")


def test_email_pattern_stays_fast_on_a_long_blob():
    import time
    t = time.time()
    _plain().text("a." * 20000 + " x" * 10 + "z" * 60000)
    assert time.time() - t < 2
