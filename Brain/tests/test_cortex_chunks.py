"""shared/cortex_chunks.py: structure-aware chunking and the incremental key."""
from shared.cortex_chunks import MAX_WORDS, MIN_WORDS, page_chunks, render_spec


def words(n: int, w: str = "word") -> str:
    return " ".join([w] * n)


def page(body: str, **kw) -> dict:
    return {"project": "ai-scheduling", "slugPath": "docs/panels", "title": "Panel interviews",
            "nodeType": "page", "body": body, **kw}


BODY = (f"## Setup\n{words(120, 'setup')}\n\n"
        f"## Rules\n{words(120, 'rules')}\n\n"
        f"### Notice period\n{words(120, 'notice')}\n")


def test_cuts_at_headings_and_carries_the_breadcrumb():
    cs = page_chunks(page(BODY), "AI Scheduling")
    assert [c.breadcrumb for c in cs] == [
        "AI Scheduling > Panel interviews > Setup",
        "AI Scheduling > Panel interviews > Rules",
        "AI Scheduling > Panel interviews > Rules > Notice period",
    ]
    assert [c.ordinal for c in cs] == [0, 1, 2]


def test_unchanged_page_gives_identical_keys():
    assert [c.key for c in page_chunks(page(BODY))] == [c.key for c in page_chunks(page(BODY))]


def test_editing_one_section_changes_only_that_chunks_key():
    before = page_chunks(page(BODY))
    after = page_chunks(page(BODY.replace(words(120, "rules"), words(120, "changed"))))
    assert [a.key == b.key for a, b in zip(before, after)] == [True, False, True]


def test_renamed_heading_counts_as_new_content():
    before = page_chunks(page(BODY))
    after = page_chunks(page(BODY.replace("## Setup", "## Getting set up")))
    assert before[0].key != after[0].key and before[0].text == after[0].text


def test_hash_lines_inside_a_code_fence_are_not_headings():
    body = f"## Example\n{words(100)}\n\n```bash\n# not a heading\necho hi\n```\n"
    cs = page_chunks(page(body))
    assert len(cs) == 1 and "# not a heading" in cs[0].text


def test_small_sections_merge_including_a_short_last_one():
    body = f"## A\n{words(20, 'a')}\n\n## B\n{words(120, 'b')}\n\n## C\n{words(10, 'c')}\n"
    cs = page_chunks(page(body))
    assert len(cs) == 1
    assert "B\n" in cs[0].text and "C\n" in cs[0].text  # merged headings stay visible as lines
    assert all(c.words >= MIN_WORDS for c in cs)


def test_long_section_splits_at_paragraphs_but_never_inside_a_table():
    table = "\n".join(["| a | b |", "| --- | --- |"] + [f"| {words(8)} | x |" for _ in range(30)])
    body = "## Long\n" + "\n\n".join([words(150, "p1"), words(150, "p2"), table, words(150, "p3")])
    cs = page_chunks(page(body))
    assert len(cs) > 1
    holding = [c for c in cs if "| --- | --- |" in c.text]
    assert len(holding) == 1 and holding[0].text.count("| x |") == 30
    assert all(c.words <= MAX_WORDS or "| --- |" in c.text for c in cs)


def test_images_become_alt_text():
    cs = page_chunks(page(f"## Shot\n{words(100)}\n\n![Career sites dashboard](https://x/y.jpg)\n"))
    assert "[image: Career sites dashboard]" in cs[0].text and "https://x" not in cs[0].text


def test_api_endpoint_spec_is_rendered_into_the_chunk():
    spec = {"method": "post", "path": "/v1/docs", "summary": "Add documents",
            "parameters": [{"name": "limit", "in": "query", "required": True, "description": "max rows"}],
            "responses": {"200": {"description": "OK"}}}
    cs = page_chunks(page("Add many documents at once.", nodeType="api_endpoint", spec=spec))
    text = cs[0].text
    assert "POST /v1/docs" in text and "limit [query] (required): max rows" in text and "200 OK" in text
    assert render_spec({}) == ""


def test_faq_section_gives_one_chunk_per_question():
    faq = "\n\n".join(f"**Can I do thing {i}?** Yes, {words(15, 'answer')}." for i in range(3))
    cs = page_chunks(page(f"## Setup\n{words(120)}\n\n## ❓ Frequently Asked Questions\n{faq}\n"), "P")
    qa = [c for c in cs if "Frequently Asked Questions >" in c.breadcrumb]
    assert [c.breadcrumb.split(" > ")[-1] for c in qa] == [f"Can I do thing {i}?" for i in range(3)]
    assert all(c.text.startswith("**Can I do thing") for c in qa)


def test_release_notes_are_labelled_and_emoji_dropped():
    cs = page_chunks(page(f"## ✨ What's New\n{words(120)}\n", sectionType="release-notes"), "AI Career Sites")
    assert cs[0].breadcrumb == "AI Career Sites > [Release notes] Panel interviews > What's New"


def test_merged_sections_take_their_shared_heading():
    body = f"## Rules\n### A\n{words(30, 'a')}\n\n### B\n{words(120, 'b')}\n\n## Other\n{words(120)}\n"
    cs = page_chunks(page(body), "P")
    assert cs[0].breadcrumb == "P > Panel interviews > Rules"  # not '> Rules > A'


def test_links_keep_their_text_only():
    cs = page_chunks(page(f"## L\n{words(100)} See [Hiring Flow](/documentation/x/hiring-flow).\n"))
    assert "See Hiring Flow." in cs[0].text and "/documentation" not in cs[0].text


def test_chunk_types_and_feature_area():
    from shared.cortex_chunks import feature_area
    faq = "\n\n".join(f"**Q{i}?** {words(10)}" for i in range(2))
    cs = page_chunks(page(f"## Setup\n{words(120)}\n\n## FAQ\n{faq}\n"))
    assert [c.chunk_type for c in cs] == ["section", "faq_question", "faq_question"]
    api = page_chunks(page("x", nodeType="api_endpoint", spec={"method": "get", "path": "/a"}))
    assert api[0].chunk_type == "api_endpoint"
    assert feature_area("documentation/features/set-goals-and-caps/goals-and-caps") == "set-goals-and-caps"
    assert feature_area("api/job-management-apis/delete-job") == "job-management-apis"
    assert feature_area("documentation/overview") is None and feature_area("overview") is None


def test_empty_body_gives_no_chunks():
    assert page_chunks(page("")) == []
