"""Plan -> Gather -> Write: one answer path for every question about a situation.

WHY THIS EXISTS. Intake sorted each message into one of nineteen intents, and each intent
showed its model a narrow slice: a follow-up saw ONE exchange, a procedure saw the playbook's
steps but not its pitfalls or phrasing, and phrasing/pitfalls printed a stored list with no
model at all. A message spanning several of those ("give me the playbook, some interactions,
what to keep in mind") could only land in one, so it got a quarter of an answer, and every
answer read like the template it came from.

Here there is one path:

1. PLAN (one model call). Read the message and the conversation; decide what kind of
   question it is and write one to `MAX_SEARCHES` short searches -- one for a narrow
   question, several angles for a broad one. Replaces intake's routing call, so a question
   costs about what it did before.
2. GATHER (no model). Embed every search in one call, take the nearest exchanges for each,
   interleave and dedupe them, and attach the WHOLE playbook of the situations they hit.
3. WRITE (one model call). The writer sees all of it plus the conversation and answers in
   whatever shape the question needs, citing one verbatim quote.

THE GATE IS THE SAME GATE (`grounding.check`). Its sources are every exchange shown and every
evidence quote of every playbook shown -- key moves, phrasing and pitfalls alike -- because
the rule is "cite something you were actually shown", and the writer was shown all of them.
One verified quote per answer, not one per point: the product decision of 2026-10-10.

WHAT IS GIVEN UP, deliberately: the playbook intents printed stored text with no invention
risk; here a model writes from that text. And searches are written by the planner rather
than checked to be the CSM's own words (ADR 0006/0014's rule), because splitting a broad
question into angles needs words the CSM did not type. The planner is told never to search
on Ask Naren's own earlier answers, which is the mechanism ADR 0006 guarded against.

The two questions about the WHOLE corpus -- what it covers and what comes up most -- stay
rendered from stored rows (`rendering.discovery`, `rendering.frequency`): there is no
situation to search for, and a list of the taxonomy cannot invent a scenario.
"""
from __future__ import annotations

import asyncio
import contextvars
import datetime
import json
import re
import sys
import time
import uuid
from collections import Counter

from ask_naren import (answering, citations, experts, grounding, product_docs, rendering,
                       threads)
from ask_naren.retrieval import Match, RetrievalPool
from shared.gateway import GatewayReplyNotJSON

PLAN_REASONING_EFFORT = "low"
PLAN_MAX_TOKENS = 2048
#: LOW, not the single-search path's medium: measured 2026-10-10 on four live questions,
#: medium spent ~2,000 reasoning tokens before a 3,000-character answer and took 18-28s of a
#: 30s request deadline on its own.
WRITE_REASONING_EFFORT = "low"

#: A broad question splits into at most this many angles. Four covers "how it goes / what to
#: say / what goes wrong / what happened next"; more dilutes the shortlist each angle gets.
MAX_SEARCHES = 4
#: Searches are short phrases of the situation. Long framed text drags every query toward
#: every other (`ask-naren/docs/findings/answer-failure-modes.md`, the framing probe).
MAX_SEARCH_CHARS = 200
#: Search the CSM's message as written alongside the planner's searches (`with_message`).
#: ON. Measured 2026-11-07: no difference on the golden set, but every held-out pairwise read
#: with it on beat the old code by more than any read with it off, and on with long quotes beat
#: off with short quotes head-to-head 18-13. Its cost is a fuller shortlist and a longer writer
#: prompt (median ~57k chars vs ~48k). `ask-naren/golden/README.md`.
SEARCH_CSM_WORDS = True
#: The planner writes a `why_search` (a field of its own in its JSON) aimed at Naren's REASON a
#: result comes about, for questions about getting a client results; it is searched alongside the
#: rest. Built 2026-11-07 for Naren's "explain the why": his reasoning for "hire nurses faster"
#: (track down the funnel, then optimize to quality) sits in calls about tracking, which no topic
#: search reaches; a writer rule to borrow reasons from other situations cost answer quality, and
#: a bullet asking the planner for such a search was skipped. OFF until measured.
SEARCH_FOR_THE_WHY = False
#: The writer's JSON carries a `why` key, written before `answer`: the reason Naren gives for why
#: the approach gets the client the result, and the answer states it. Built 2026-11-08 after a
#: bug hunt found the search already brings Naren's reasons for "hire nurses faster" to the writer
#: (the funnel-indicators playbook 3/3, pair 1795 2/3) and the writer prompt dropped them: rule 1
#: skips exchanges answering a different question, each exchange carried Layer B's situation
#: label (pair 1795 is filed under a craigslist situation), and the header claimed a ranking the
#: interleaved list does not have. ON also drops that label and that claim. OFF until measured.
WRITER_STATES_THE_WHY = False

#: Product facts age; how a client was handled does not (exec feedback via Vignesh, 2026-12-16:
#: "no 2025 data for AI products", answered by keeping every call). ON does two things, both
#: decided in code: recent calls rank first among near-equal matches (RECENT_BONUS), and the
#: response lists the older AI-product calls an answer used so the card can say so
#: (`older_calls`). Writer rules were tried first and dropped (golden runs 2026-12-17/18): one to
#: date old facts was ignored (0 of 73 answers dated an older call), and one banning prices from
#: calls also blocked current ones (a per-credit price from an August 2026 call). OFF is exactly
#: the behaviour before this existed.
CURRENT_FACTS = True
#: A call is "recent" when it is at most this old; an undated call is never recent.
RECENT_DAYS = 365
#: Added to a recent call's cosine when ranking a search's matches. Small on purpose: it breaks
#: near-ties toward the newer call and does not let a weak recent match beat a clearly better one.
RECENT_BONUS = 0.01
#: Whose older calls the card warns about: the AI-product experts the exec feedback is about.
#: Naren's onboarding calls are nearly all older and are not flagged.
AGE_NOTE_EXPERTS = ("prateek", "paul")


def _today() -> datetime.date:
    return datetime.date.today()


def _is_recent(call: str) -> bool:
    when = citations.call_date(call)
    return when is not None and (_today() - when).days <= RECENT_DAYS


def _recent_first(matches: list[Match], k: int) -> list[Match]:
    """The k best of a search's matches once recent calls get RECENT_BONUS. Each Match keeps its
    real cosine; only the order changes."""
    scored = sorted(matches, key=lambda m: -(m.cosine + (RECENT_BONUS if _is_recent(
        str(m.pair.get("call_filename", ""))) else 0.0)))
    return scored[:k]


def _older_calls(calls: list[str], expert_of_call: dict[str, str], label_for) -> list[dict]:
    """The calls an answer used that are older than RECENT_DAYS (or undated) and belong to an
    AI-product expert, for the card's note. Decided here, never by the writer."""
    out, seen = [], set()
    for call in calls:
        if not call or call in seen or expert_of_call.get(call) not in AGE_NOTE_EXPERTS:
            continue
        seen.add(call)
        if not _is_recent(call):
            when = citations.call_date(call)
            out.append({"label": label_for(call) or call, "call_filename": call,
                        "date": when.isoformat() if when else None,
                        "expert": expert_of_call[call]})
    return out


#: Nearest exchanges taken per search, and the cap on the merged list the writer sees. 20 is
#: the shortlist the single-search path ships with (ADR 0014's update); several searches
#: share a slightly larger budget rather than multiplying it.
PER_SEARCH_K = 12
MAX_EXCHANGES = 24
#: Playbooks attached: the situations the gathered exchanges fall in most often.
MAX_PLAYBOOKS = 2
#: Product-docs chunks (ADR 0020), found with the SAME search vectors as the exchanges, so docs
#: cost no extra embedding call: the nearest few per search, interleaved like the exchanges.
#: Measured 2026-12-15 on 33 real product questions: 76% had an answering chunk in the top 3.
PER_SEARCH_DOCS = 3
MAX_DOC_CHUNKS = 6

#: The writer's second attempt (after a failed quote) starts only with this much of the
#: request deadline left; a generation over this much material takes most of it.
RETRY_NEEDS_SECONDS = 12.0

SITUATION = "situation"
TOPICS = "topics"
FREQUENCY = "frequency"
CLARIFY = "clarify"
OUT_OF_SCOPE = "out_of_scope"
#: A rework: the planner judged that the answer is mostly in the conversation already. The
#: writer gets the conversation, the material the last answer rested on -- its exchange and
#: its situation's playbook -- AND what the planner's backup searches find, and the quote is
#: checked against all of it. It searched nothing until 2026-11-07; on Naren's golden set a
#: NEW question on a topic the thread had touched was planned as a rework in most runs, and
#: the carried material alone could not answer it. The planner is given the principle, not
#: a list of cases, so the call is its own.
FROM_CONVERSATION = "from_conversation"
#: No search and no writer: the message is conversation with Ask Naren itself, not a request
#: for anything Naren knows. The planner's own short `reply` is sent back, and it is told to
#: give no advice or claim about client work -- a message needing any is a situation.
CONVERSATION = "conversation"
KINDS = (SITUATION, FROM_CONVERSATION, CONVERSATION, TOPICS, FREQUENCY, CLARIFY,
         OUT_OF_SCOPE)

#: Sent when the planner picks `conversation` but writes no reply.
CONVERSATION_FALLBACK = ("Hi! Describe a client situation, or what a client said, and I'll "
                         "answer from how Naren handled it on his calls.")


def conversation_fallback(people: list[str]) -> str:
    """CONVERSATION_FALLBACK, naming whose calls are consulted when it is not Naren alone (B9)."""
    if people == ["Naren"]:
        return CONVERSATION_FALLBACK
    return ("Hi! Describe a client situation, or what a client said, and I'll answer from how "
            f"{_names(people)} handled it on their calls.")

#: Echoed as `intake.intent` on every response from this path, so a stored response says
#: which pipeline produced it.
INTENT = "composed"

def plan_schema(loaded: list[str] | None = None) -> dict:
    """The planner's JSON schema; `why_search` exists only while `SEARCH_FOR_THE_WHY` is on,
    and `experts` only when more than one person is loaded (`named_in_question`)."""
    properties = {
        "kind": {"type": "string", "enum": list(KINDS)},
        "searches": {"type": "array", "items": {"type": "string"}, "maxItems": MAX_SEARCHES},
        "question": {"type": "string"},
        "reply": {"type": "string"},
    }
    if SEARCH_FOR_THE_WHY:
        properties["why_search"] = {"type": "string"}
    if loaded and len(loaded) > 1:
        properties["experts"] = {"type": "array", "items": {"type": "string",
                                                            "enum": list(loaded)}}
    return {"name": "ask_naren_plan", "strict": True,
            "schema": {"type": "object", "additionalProperties": False,
                       "required": list(properties), "properties": properties}}


#: Appended to a no-match decline for a question that NAMED whom to consult (B4).
NAMED_ADVICE = "Ask again without naming them to search the calls you have ticked."

# -- plan --------------------------------------------------------------------------------

def loaded_people(pool) -> list[str]:
    """Whose exchanges are in this Brain at all, whoever the CSM ticked. ["Naren"] on a Brain
    that holds only him."""
    keys = {experts.expert_of(p.get("scenario_key")) for p in getattr(pool, "pairs", ())}
    return [experts.name_of(k) for k in experts.in_order(keys or {experts.NAREN})]


def consulted_people(pool) -> list[str]:
    """Whose calls this question can draw on: the people whose exchanges are in the pool,
    narrowed to whom the CSM chose to consult. ["Naren"] on a Brain that holds only him."""
    keys = {experts.expert_of(p.get("scenario_key")) for p in getattr(pool, "pairs", ())}
    chosen = experts.consulted()
    if chosen is not None:
        keys &= set(chosen)
    keys = keys or {experts.NAREN}
    return [experts.name_of(k) for k in experts.in_order(keys)]


#: Told to the planner only when product docs are searched (ADR 0020): without it a question
#: about how a product works reads as "not about client work" when no call covers it.
_DOCS_INTRO = (" Ask Naren can also answer from Joveo's official product documentation, so a "
               "question about what a Joveo product does or how to set it up is answerable "
               "even when no call covers it.")


def _plan_intro(people: list[str], docs: bool = False) -> list[str]:
    """What the planner is told it is searching. With only Naren, the exact text it always
    had. With other experts (2026-12-02), whose calls they are and what they cover: their
    calls are largely clients and partners evaluating Joveo's products, so a question about
    how a product works is answerable there -- without this, the planner judged such a
    question "not about client work" and declined it unsearched. With product docs, one
    sentence more; without them, unchanged."""
    lines = _plan_intro_calls(people)
    return [lines[0] + _DOCS_INTRO] if docs else lines


def _plan_intro_calls(people: list[str]) -> list[str]:
    if people == ["Naren"]:
        return ['You plan the lookups for "Ask Naren", an internal Joveo tool. A CSM (customer '
                "success manager) asks about client situations, and Ask Naren answers from "
                "Naren's real recorded client calls -- Naren is Joveo's most experienced CSM. "
                "The calls are mostly about getting clients live (onboarding, setup, tracking, "
                "integrations, budgets, reporting), with some about running campaigns."]
    others = [n for n in people if n != "Naren"]
    line = ('You plan the lookups for "Ask Naren", an internal Joveo tool. A CSM (customer '
            "success manager) asks about client situations, and Ask Naren answers from the "
            f"real recorded client calls of {_names(people)}, senior people at Joveo.")
    if "Naren" in people:
        line += (" Naren, Joveo's most experienced CSM, is mostly getting clients live "
                 "(onboarding, setup, tracking, integrations, budgets, reporting), with some "
                 "running campaigns.")
    line += (f" {_names(others)} {'is' if len(others) == 1 else 'are'} mostly with clients, "
             "prospects and partners evaluating Joveo's products, including its AI products, "
             "so how those products work, what they do, and how they are priced and sold are "
             "on these calls too.")
    return [line]


def build_plan_prompt(message: str, turns, people: list[str] | None = None,
                      loaded: list[str] | None = None, docs: bool = False) -> str:
    """`people` is whom this question is answered from; `loaded` is everyone in the Brain.
    With one person loaded (or `loaded` not given), no `experts` field: the prompt Naren's
    Brain always had. `docs` says product docs are searched too (ADR 0020)."""
    people = people or ["Naren"]
    naming = bool(loaded) and len(loaded) > 1
    calls = "Naren's calls" if people == ["Naren"] else "these calls"
    source = ("Naren's real client calls" if people == ["Naren"]
              else f"the real client calls of {_names(people)}")
    lines = [*_plan_intro(people, docs), ""]
    if turns:
        lines += ["The conversation so far, oldest first:", "", threads.render(turns), ""]
    lines += [
        f"The CSM's message now: {message}",
        "",
        "Decide what kind of message this is (`kind`):",
        f'  "situation"    -- answering needs something from {calls} that this '
        "conversation does not already contain. Most messages are this.",
        '  "from_conversation" -- everything the answer needs is already in this '
        "conversation: what Ask Naren has said so far, and what that was based on, is "
        f"enough, and searching {calls} again would add nothing the answer needs. "
        "Decide by what the answer needs, not by how the message is worded. An earlier "
        "answer covers only what it was asked: a question none of them answered is a "
        "situation, even when the conversation has already touched its topic. Impossible "
        "before Ask Naren has answered anything.",
        '  "conversation" -- the message is talk with Ask Naren itself rather than a request '
        "for anything Naren knows, so neither his calls nor this conversation's material is "
        "needed to reply. Write the reply in `reply`: one or two friendly sentences as Ask "
        f"Naren, which answers CSMs from {source}. The reply gives no advice, "
        "facts or claims about client work or about Naren -- if replying would need any, "
        "the kind is not this.",
        '  "topics"       -- asks what Ask Naren covers or knows about in general, with no '
        "particular situation named.",
        '  "frequency"    -- asks which situations come up most often with clients.',
        '  "clarify"      -- no situation can be identified even with the conversation. '
        "Put one short question back to the CSM in `question`.",
        ('  "out_of_scope" -- clearly not about client work or Joveo\'s products at all.'
         if docs else '  "out_of_scope" -- clearly not about client work at all.'),
        "",
        "For a situation, write `searches`: 1 to 4 short phrases (5 to 15 words each) "
        "describing what a client would be raising or discussing on a call, in plain "
        f"words. These are matched against what CLIENTS said on {calls}, so describe "
        "the client's side, not the CSM's request -- never "
        + ("'how would Naren reply to'." if people == ["Naren"] else "'how would they reply to'."),
        "  - A narrow question (one client remark, one thing to say) needs ONE search. If "
        "the CSM quotes the client, that quote is the search.",
        "  - A broad question ('tell me everything about X', 'playbook and what to keep in "
        "mind') needs several, each a different angle: setting it up, what goes wrong or "
        "gets pushback, what the client asks for, how it gets verified or followed up.",
        "  - A follow-up ('tell me more', 'what about this') is about the situation the "
        "conversation is on: write searches for what the CSM wants NOW, naming that "
        "situation in your own words.",
        "  - Never copy Ask Naren's earlier answers into a search -- they describe an "
        "exchange already found, and searching on them only finds it again.",
        "",
        "For from_conversation, still write the searches you would use if the earlier "
        "material turns out not to be available.",
        "",
        *([f"`experts`: the people, among {_names(loaded)}, whose calls or approach the CSM "
           "asks for in particular, as opposed to anyone else's. Empty when the message asks "
           "for no one in particular.", ""] if naming else []),
        *(["For a situation, also write `why_search`. When the question is about getting a "
           "client results, it is one short search for Naren explaining the reason Joveo's "
           "approach produces that result -- how Joveo measures or optimizes towards it -- not "
           "the channel or topic the question names. Leave it empty when the question is not "
           "about getting results.", ""] if SEARCH_FOR_THE_WHY else []),
        "Respond as JSON: `kind`, `searches` (empty unless kind is situation or "
        "from_conversation), `question` (empty unless kind is clarify), `reply` (empty "
        "unless kind is conversation)"
        + (", `why_search` (empty unless kind is situation)" if SEARCH_FOR_THE_WHY else "")
        + (", `experts`." if naming else "."),
    ]
    return "\n".join(lines)


def fallback_plan(message: str) -> dict:
    """What runs when the planner fails: search the message as written -- a working tool."""
    return {"kind": SITUATION, "searches": [" ".join(message.split())[:MAX_SEARCH_CHARS]],
            "question": "", "reply": ""}


def _usable_plan(payload: dict, message: str) -> dict:
    kind = payload.get("kind")
    if kind not in KINDS:
        return fallback_plan(message)
    question = str(payload.get("question") or "").strip()
    if kind == CLARIFY and not question:
        return fallback_plan(message)
    searches: list[str] = []
    for raw in payload.get("searches") or []:
        text = " ".join(str(raw).split())[:MAX_SEARCH_CHARS]
        if text and text.lower() not in {s.lower() for s in searches}:
            searches.append(text)
    searches = searches[:MAX_SEARCHES]
    if kind == SITUATION and not searches:
        return fallback_plan(message)
    why = " ".join(str(payload.get("why_search") or "").split())[:MAX_SEARCH_CHARS]
    named = payload.get("experts")
    return {"kind": kind, "searches": searches, "question": question,
            "reply": str(payload.get("reply") or "").strip(),
            "why_search": why if SEARCH_FOR_THE_WHY and kind == SITUATION else "",
            "experts": [str(n) for n in named] if isinstance(named, list) else []}


def named_in_question(the_plan: dict, pool, message: str = "") -> frozenset[str] | None:
    """The expert keys the CSM's question asks for by name (B4, 2026-12-03), or None to
    leave the ticks as they are.

    APPLIED LIKE THE PICKER, AND OVER IT for this one question: "how would Paul handle X"
    asked with only Naren ticked is a request for Paul, so it is answered from Paul's calls.
    Only people loaded in this Brain count. NAREN'S NAME ALONE NARROWS NOTHING: the tool is
    called Ask Naren, and "how would Naren reply" is how CSMs address it, not a request to
    leave Prateek and Paul out.

    A NAME COUNTS ONLY IF IT IS IN THIS MESSAGE (bug hunt, 2026-12-03): the planner's field
    is a model's reading, and an earlier turn that named Paul, or a guess, must not override
    the ticks on a message that names no one."""
    loaded = {experts.expert_of(p.get("scenario_key")) for p in getattr(pool, "pairs", ())}
    said = set(re.findall(r"[a-z]+", message.lower()))
    keys = {str(n).strip().lower() for n in the_plan.get("experts") or ()} & loaded & said
    if not keys or keys == {experts.NAREN}:
        return None
    return frozenset(keys)


def with_message(searches: list[str], message: str) -> list[str]:
    """The planner's searches plus the CSM's message as written, unless already among them.

    Added 2026-11-07: on Naren's golden set the planner's rewording sometimes moved off what
    he asked, and the message itself is the one search that cannot. It is one more phrase in
    the same embedding call. The finding that framed CSM text drags retrieval
    (`ask-naren/docs/findings/answer-failure-modes.md`) is why it is an EXTRA search,
    interleaved with the planner's, rather than the only one.
    """
    text = " ".join(message.split())[:MAX_SEARCH_CHARS]
    if not text or text.lower() in {s.lower() for s in searches}:
        return list(searches)
    return [*searches, text]


async def plan(message: str, turns, gateway, people: list[str] | None = None,
               loaded: list[str] | None = None, docs: bool = False) -> dict:
    """The plan for this message. Never raises: a failed plan is the message searched as is."""
    started = time.perf_counter()
    try:
        payload, meta = await gateway.chat_json(
            build_plan_prompt(message, turns, people, loaded, docs), model=answering.CHAT_MODEL,
            reasoning_effort=PLAN_REASONING_EFFORT, temperature=answering.TEMPERATURE,
            max_tokens=PLAN_MAX_TOKENS, no_cache=True, schema=plan_schema(loaded))
    except Exception as e:                  # noqa: BLE001 -- see the docstring
        _trace("plan", seconds=time.perf_counter() - started, failed=type(e).__name__)
        return fallback_plan(message)
    the_plan = _usable_plan(payload if isinstance(payload, dict) else {}, message)
    _trace("plan", seconds=time.perf_counter() - started, kind=the_plan["kind"],
           searches=len(the_plan["searches"]), named=the_plan.get("experts") or [],
           **_usage(meta))
    return the_plan


# -- gather ------------------------------------------------------------------------------

async def gather(searches: list[str], pool: RetrievalPool, *, embed_query,
                 playbook_for=None) -> tuple[list[Match], list[tuple[str, dict]]]:
    """The exchanges and playbooks the writer will see (no product docs): `gather_all`."""
    matches, playbooks, _docs = await gather_all(searches, pool, embed_query=embed_query,
                                                 playbook_for=playbook_for)
    return matches, playbooks


def _interleave_docs(docs, vectors, n: int) -> list:
    """The nearest product-docs chunks per search, interleaved by rank like the exchanges, one
    copy each. Exact search over a few thousand chunks in memory, so no await is needed."""
    ranked = [docs.search(vectors[i], k=PER_SEARCH_DOCS) for i in range(n)]
    seen: set = set()
    out: list = []
    for position in range(PER_SEARCH_DOCS):
        for hits in ranked:
            if position >= len(hits) or len(out) >= MAX_DOC_CHUNKS:
                continue
            key = (hits[position].url, hits[position].text)
            if key not in seen:
                seen.add(key)
                out.append(hits[position])
    return out


async def gather_all(searches: list[str], pool: RetrievalPool, *, embed_query,
                     playbook_for=None, docs=None
                     ) -> tuple[list[Match], list[tuple[str, dict]], list]:
    """The exchanges, playbooks and (with `docs`, ADR 0020) product-docs chunks the writer
    will see. Docs are searched with the SAME vectors, so they add no embedding call.

    Exchanges are INTERLEAVED by rank across searches -- every search's nearest, then every
    search's second -- so a broad question's narrower angles are not crowded out by whichever
    angle happens to sit in a denser part of the corpus. A pair found by two searches appears
    once, at its first position.

    Playbooks are chosen by how many gathered exchanges fall in each situation, so the
    writer gets the play for what the searches actually landed on rather than for a scenario
    a model named.
    """
    started = time.perf_counter()
    vectors = await embed_query(searches)
    embedded = time.perf_counter()
    if CURRENT_FACTS:
        # Twice as many from the store, then recent calls first among near-equal matches.
        wide = await asyncio.gather(*(pool.topk(vectors[i], 2 * PER_SEARCH_K)
                                      for i in range(len(searches))))
        ranked = [_recent_first(found, PER_SEARCH_K) for found in wide]
    else:
        ranked = await asyncio.gather(*(pool.topk(vectors[i], PER_SEARCH_K)
                                        for i in range(len(searches))))
    if not any(ranked):
        # The same infrastructure fault `answer_situation` raises on: the store and the pool
        # disagree about what exists. Not a decline -- see there.
        raise RuntimeError(
            "retrieval returned no kb_pair the pool authorises -- the vector store and the "
            "pool disagree about what exists. Run ops/check_vector_coverage.py.")

    seen: set = set()
    merged: list[Match] = []
    for position in range(PER_SEARCH_K):
        for matches in ranked:
            if position >= len(matches) or len(merged) >= MAX_EXCHANGES:
                continue
            match = matches[position]
            key = match.pair.get("pair_id", id(match.pair))
            if key not in seen:
                seen.add(key)
                merged.append(match)

    playbooks: list[tuple[str, dict]] = []
    if playbook_for is not None:
        counts = Counter(m.pair["scenario_key"] for m in merged)
        for key, _n in counts.most_common():
            row = playbook_for(key)
            document = (row or {}).get("playbook") if row else None
            if document:
                playbooks.append((key, document))
            if len(playbooks) >= MAX_PLAYBOOKS:
                break
    doc_hits = _interleave_docs(docs, vectors, len(searches)) if docs is not None else []
    _trace("gather", seconds=time.perf_counter() - started,
           embed_seconds=embedded - started,
           pair_ids=[m.pair.get("pair_id") for m in merged],
           scenarios=dict(Counter(m.pair["scenario_key"] for m in merged).most_common(4)),
           playbooks=[key for key, _ in playbooks],
           **({"doc_pages": [h.url for h in doc_hits]} if docs is not None else {}))
    return merged, playbooks, doc_hits


# -- write -------------------------------------------------------------------------------

def situation_label(scenario_key: str) -> str:
    """A topic as a person reads it: without an expert's `prateek:` prefix (Naren's keys
    have none, so his labels are unchanged)."""
    return experts.topic_slug(scenario_key).replace("_", " ")


def _evidence_line(entry: dict, label_for, who: str = "Naren") -> str:
    call = entry.get("call", "")
    label = label_for(call) if call else ""
    where = f"{call}" + (f" -- {label}" if label and label != call else "")
    return f'{who} said: "{entry.get("quote", "")}" (call: {where})'


def other_experts(pairs: list[dict], playbooks: list[tuple[str, dict]]) -> list[str]:
    """Who besides Naren the writer's material comes from. EMPTY means every line is
    Naren's, and then the prompt is exactly what it was before experts existed -- so adding
    an expert cannot move an answer built only from Naren's calls."""
    names = {experts.speaker(p.get("scenario_key")) for p in pairs}
    names |= {experts.speaker(k) for k, _ in playbooks}
    return sorted(names - {experts.name_of(experts.NAREN)})


def _names(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def _docs_block(docs) -> list[str]:
    """Product-docs chunks as the writer sees them (ADR 0020): each with its breadcrumb, which
    names the product and marks release notes, and the page url it is cited by."""
    lines = ["", "OFFICIAL PRODUCT DOCS -- Joveo's published documentation: what each product "
                 "does and how it is set up, as Joveo states it. These are not anyone's words "
                 "on a call:"]
    for n, hit in enumerate(docs, 1):
        dated = (f" (last updated {str(hit.page_updated_at)[:10]})"
                 if hit.page_kind == "release-notes" and hit.page_updated_at else "")
        lines += ["", f"  [D{n}] {hit.breadcrumb}{dated}",
                  *(f"      {line}" for line in hit.text.splitlines() if line.strip()),
                  f"      (doc: {hit.url})"]
    return lines


#: The writer's rules for product docs, added only when docs were shown (ADR 0020).
_DOCS_RULES = [
    # Golden runs 2026-12-15: under "use whichever actually answers the question", docs became
    # the answer's main source on 17 of 33 of Naren's questions that his calls already answer,
    # and pulled general answers into setup detail (N1104-02). The docs now complement and
    # supplement the calls instead of replacing them.
    "- The calls show how a real client situation was handled; the product docs say what a "
    "product does and how it is set up. When the calls answer the question, they are the "
    "answer: use the docs to complement and supplement it -- what the calls leave out, or a "
    "product fact the calls have out of date -- never to replace it or to take it into more "
    "detail than the question asks for. When the calls do not answer it, the docs may answer "
    "it on their own.",
    "- On what a product does, is called or includes, the docs are current and the calls may "
    "be older: where they disagree, follow the docs and say so.",
    # 2026-12-15 a bare "never present a docs passage as said on a call" let 1 of 14 answers
    # credit docs content to the expert; "say where each point comes from" then fixed that but
    # made the writer give every source its own point, so Prateek's general platform-fee line
    # landed in the Craigslist pricing answer (N1104-05) in 6 of 20 replays. This wording asks
    # for the docs label without the per-source split: 0 of 20, no misattribution (2026-12-16).
    "- A point from the product docs is Joveo's documentation, never something anyone said "
    "or does on a call: when you use one, say it comes from Joveo's product documentation.",
    "- A docs passage marked [Release notes] announces a launch: when you use one, say it is "
    "from those release notes.",
]


def build_write_prompt(message: str, turns, searches: list[str], pairs: list[dict],
                       playbooks: list[tuple[str, dict]], label_for, *,
                       reworking: bool = False, carried: int = 0, docs=()) -> str:
    """The writer's prompt. On a rework, the first `carried` of `pairs` are what the last
    answer rested on and the rest are what the backup searches found. `docs` are product-docs
    chunks (ADR 0020); with none, the prompt is exactly what it was before docs existed."""
    others = other_experts(pairs, playbooks)
    calls_of = "these calls" if others else "Naren's calls"
    lines = [
        'You are "Ask Naren", an internal Joveo tool. A CSM (customer success manager) asks '
        "about client situations, and you answer from Naren's real recorded client calls. "
        "Naren is Joveo's most experienced CSM.",
        "",
    ]
    if others:
        lines[0] += (f" Some of the material below comes instead from the client calls of "
                     f"{_names(others)}, also senior people at Joveo; every line says who "
                     f"said it.")
    if docs:
        lines[0] += (" You can also answer from Joveo's official product documentation, shown "
                     "below.")
    if turns:
        lines += ["The conversation so far, oldest first:", "", threads.render(turns), ""]
    lines.append(f"The CSM's message now: {message}")
    if reworking:
        lines += ["", "The CSM wants you to rework what you have already told them. Below is "
                      "the material your last answer rested on, then what was looked up in "
                      "case the request needs more."]
        if carried:
            lines += ["", f"THE REAL EXCHANGE from {calls_of} your last answer rested on:"]
    for n, pair in enumerate(pairs, 1):
        if n == carried + 1:
            lines += ["", "What was looked up for it: " + "; ".join(searches), "",
                      f"REAL EXCHANGES from {calls_of}, in no particular order:"
                      if WRITER_STATES_THE_WHY else
                      f"REAL EXCHANGES from {calls_of}, closest first within each lookup:"]
        call = pair["call_filename"]
        label = label_for(call) or call
        filed = ("" if WRITER_STATES_THE_WHY
                 else f"; situation: {situation_label(pair['scenario_key'])}")
        lines += ["",
                  f"  [{n}] Client said: {pair['trigger_text']}",
                  f"      {experts.speaker(pair.get('scenario_key'))} replied: "
                  f"{pair['response_text']}",
                  f"      (call: {call} -- {label}{filed})"]

    for scenario_key, playbook in playbooks:
        who = experts.speaker(scenario_key)
        naren = experts.is_naren(scenario_key)
        lines += ["", f"HOW {who.upper()} RUNS \"{situation_label(scenario_key)}\", distilled "
                      f"from many of {'his' if naren else 'their'} calls:",
                  f"  When it comes up: {playbook.get('situation_signature', '')}"]
        arc = [str(s).strip() for s in (playbook.get("arc") or []) if str(s).strip()]
        if arc:
            lines.append(f"  The order {'he usually runs' if naren else 'they usually run'}"
                         f" it in: " + " -> ".join(arc))
        for move in answering.procedure_moves(playbook):
            lines += [f"  Move: {move.get('name', '')} -- {move.get('criterion', '')}"]
            lines += [f"    {_evidence_line(e, label_for, who)}"
                      for e in move.get("evidence") or []]
        phrasing = playbook.get("signature_language") or []
        if phrasing:
            lines.append(f"  How {'he phrases' if naren else 'they phrase'} it:")
            lines += [f"    {_evidence_line(e, label_for, who)}" for e in phrasing]
        pitfalls = playbook.get("pitfalls_and_variants") or []
        if pitfalls:
            lines.append("  What to watch out for:")
            for item in pitfalls:
                lines.append(f"    - {item.get('text', '')}")
                lines += [f"      {_evidence_line(e, label_for, who)}"
                          for e in item.get("evidence") or []]

    if docs:
        lines += _docs_block(docs)

    lines += [
        "",
        "Write the answer to what the CSM actually asked.",
        ("- Start from whatever answers this same question -- an exchange where someone "
         "answers it, or a docs passage that does -- and build the answer on it. Use the rest "
         "of the material only for what that leaves out, and skip anything on the topic that "
         "answers a different question." if docs else
         ("- Start from the exchanges where someone answers this same question, and build "
          "the answer on what they said there. Use the rest" if others else
          "- Start from the exchanges where Naren answers this same question, and build the "
          "answer on what he said there. Use the rest")
         + " of the material only for what those "
         "exchanges leave out, and skip anything on the topic that answers a different "
         "question."),
        *(_DOCS_RULES if docs else []),
        ("- Keep the substance of what was said, not just its topic: the reasons given for "
         "why it matters to the client, and any offer, condition or next step committed to. "
         "Features without the reasons lose what makes these answers work." if others or docs else
         "- Keep the substance of what Naren said, not just its topic: the reasons he gives "
         "for why it matters to the client, and any offer, condition or next step he commits "
         "to. Features without his reasons lose what makes his answers work."),
        *(["- When you give a why, the answer states it: it is what lets the CSM make the case "
           "to the client."] if WRITER_STATES_THE_WHY else []),
        "- Answer in the form the question asks for. A question put the way a client would "
        "put it gets an answer the CSM can say to that client, speaking as Joveo. A question "
        f"about handling a situation gets a walkthrough of how "
        f"{'they handle' if others else 'to handle' if docs else 'Naren handles'} it. Fit the "
        "length to that.",
        f"- Where {calls_of} say different things about the same fact, go with the most "
        "recent call.",
        *(["- Say whose approach it is whenever the answer rests on someone other than Naren, "
           "and never present one person's words or approach as another's."] if others else []),
        "- When you mention a real example, name the client by the account shown beside its "
        "call, never by a person's first name from the transcript.",
        "- Everything you state must come from the material above. Do not add product "
        "facts, numbers, timelines or promises that are not there.",
        ("- You may reuse what you already told the CSM in the conversation, reshaped as "
         "they ask, but add nothing that is neither there nor in the material above.")
        if reworking else
        ("- Use the conversation only to understand what the CSM means. It is not something "
         + ("anyone on these calls said." if others else "Naren said.")),
        "- Do not mention 'exchanges', 'the playbook', 'the material' or bracketed numbers.",
        "- Format: short paragraphs. For a longer answer you may use '## ' headings, '- ' "
        "bullets, numbered lists and **bold**. No tables, no links.",
        ("- If the request needs something that is neither in the conversation nor above, "
         "decline instead of answering.") if reworking else
        "- If nothing above is relevant to what the CSM asked, decline instead of answering.",
        "",
        "Respond as JSON with exactly these keys:",
        '  "declined": boolean,',
        *([('  "why": the reason given, anywhere in the material above, for why this '
            "approach gets the client the result they want -- in the speaker's words, so the "
            "answer can " if others else
            '  "why": the reason Naren gives, anywhere in the material above, for why this '
            "approach gets the client the result they want -- in his words, so the answer can ")
           + "state it (empty string if the material gives none, or if declined),"]
          if WRITER_STATES_THE_WHY else []),
        '  "answer": your answer (empty string if declined),',
        ('  "quote": a verbatim substring copied from ONE "... replied" or "... said" '
         if others else
         '  "quote": a verbatim substring copied from ONE "Naren replied" or "Naren said" ')
        + ("line, or from ONE docs passage, above" if docs else "line above")
        + ", one or two sentences long: the line that backs the answer's central "
        "claim, never an aside, copied exactly -- "
        + ("never from a move's own description, a 'when it comes up', or a "
           "watch-out line" if WRITER_STATES_THE_WHY else
           "never from a move, a 'when it comes up', or a watch-out line")
        + (", which are summaries rather than anyone's own words (empty string if declined),"
           if others else
           ", which are summaries rather than his words (empty string if declined),"),
        ('  "cited_call": the call or doc identifier printed beside that quote, copied exactly '
         if docs else
         '  "cited_call": the call identifier printed beside that quote, copied exactly ')
        + "(empty string if declined),",
        ('  "used_calls": the call and doc identifiers of everything you drew on.' if docs else
         '  "used_calls": the call identifiers of everything you drew on.'),
    ]
    return "\n".join(lines)


def grounding_sources(pairs: list[dict], playbooks: list[tuple[str, dict]]
                      ) -> tuple[list[grounding.GroundingSource], dict[int, str]]:
    """Every exchange shown, and every evidence quote of every playbook shown.

    Returns the sources and, for each playbook evidence entry (by identity), the scenario it
    belongs to -- an evidence quote records its call, not its situation.
    """
    sources = grounding.from_pairs(pairs)
    scenario_of: dict[int, str] = {}
    for scenario_key, playbook in playbooks:
        entries = answering.move_evidence(answering.procedure_moves(playbook))
        entries += list(playbook.get("signature_language") or [])
        for item in playbook.get("pitfalls_and_variants") or []:
            entries += list(item.get("evidence") or [])
        for entry in entries:
            scenario_of[id(entry)] = scenario_key
        sources += grounding.from_playbook_evidence(entries)
    return sources, scenario_of


#: One id per `respond` call, so every trace line of one question can be read together.
_REQUEST_ID: contextvars.ContextVar[str] = contextvars.ContextVar("ask_naren_request_id",
                                                                   default="-")


def _trace(event: str, **fields) -> None:
    """One stderr line per stage of one question (added 2026-11-07 to diagnose timeouts,
    grounding drops and run-to-run variance from a server log). Stage START lines matter:
    a request cancelled at the deadline never logs its end, so the last start line says
    which stage the time ran out in. Message text, quotes and answers are never logged."""
    record = {"event": event, "rid": _REQUEST_ID.get()}
    for key, value in fields.items():
        record[key] = round(value, 2) if isinstance(value, float) else value
    print("[ask-naren] " + json.dumps(record, ensure_ascii=False, default=str),
          file=sys.stderr, flush=True)


def _usage(meta) -> dict:
    """Token counts from a gateway reply, including reasoning tokens where reported."""
    meta = meta if isinstance(meta, dict) else {}
    details = meta.get("completion_tokens_details") or {}
    return {"prompt_tokens": meta.get("prompt_tokens"),
            "completion_tokens": meta.get("completion_tokens"),
            "reasoning_tokens": (details.get("reasoning_tokens")
                                 if isinstance(details, dict) else None)}


def _log_gate_failure(reason: str, payload: dict, sources, attempt: int, reworking: bool) -> None:
    """One stderr line per failed grounding check, so a `grounding_unverified` decline in a
    server log says WHY. A truncated quote start is logged, never the full quote."""
    record = {"event": "grounding_failed", "reason": reason, "attempt": attempt,
              "rework": reworking, **grounding.explain_failure(payload, sources)}
    print("[ask-naren] " + json.dumps(record, ensure_ascii=False), file=sys.stderr, flush=True)


def _drawn_from(used_calls, shown: set[str], label_for) -> list[dict]:
    """The calls the writer says it drew on, kept only where it was actually shown them,
    reported under the name shown."""
    out, seen = [], set()
    canonical = {grounding.call_key(name): name for name in shown}
    for raw in used_calls if isinstance(used_calls, list) else []:
        call = canonical.get(grounding.call_key(str(raw)))
        if call is not None and call not in seen:
            seen.add(call)
            out.append({"label": label_for(call) or call, "call_filename": call})
    return out


def _doc_ref(payload: dict) -> dict:
    """A product-docs page as an answer names it (ADR 0020): labelled as docs, never as a call,
    with the page url for the link, and release notes flagged."""
    release = payload.get("page_kind") == "release-notes"
    return {"label": f"{payload.get('product')} docs: {payload.get('title')}"
                     + (" (release notes)" if release else ""),
            "url": payload.get("url"), "product": payload.get("product"),
            "title": payload.get("title"), "release_notes": release}


def _docs_used(used, doc_sources, cited: dict | None) -> list[dict]:
    """The docs pages the writer says it drew on, kept only where it was shown them, one per
    page; the page the quote is from comes first."""
    by_url = {grounding.call_key(s.identifier): s.payload for s in doc_sources}
    order = ([cited["url"]] if cited else []) + [str(u) for u in (used if isinstance(used, list) else [])]
    out, seen = [], set()
    for url in order:
        payload = by_url.get(grounding.call_key(url))
        if payload is not None and payload["url"] not in seen:
            seen.add(payload["url"])
            out.append(_doc_ref(payload))
    return out


def _seconds_left(time_left) -> float | None:
    """Seconds left of the deadline, or None when there is none.

    None in TWO cases: no `time_left` was passed, or it was passed and RETURNED None --
    `admission.seconds_left` does that outside a request (`--ask`, the audit harnesses).
    Comparing that None to a number crashed every retry there (2026-11-24); a served
    request always has a deadline, so CSMs never hit it.
    """
    return None if time_left is None else time_left()


async def write(message: str, turns, searches: list[str], matches: list[Match],
                playbooks: list[tuple[str, dict]], gateway, *, label_for, time_left=None,
                carried_pairs: list[dict] = (), reworking: bool = False,
                people: list[str] | None = None, docs=()) -> dict:
    """Write and gate one answer. `docs` are product-docs chunks (ADR 0020): a third grounding
    source, cited as docs; with none, nothing here differs from before docs existed.

    `matches` is what the searches found. On a rework (`FROM_CONVERSATION`) the writer also
    gets `carried_pairs`, the exchange the last answer rested on, shown first; an exchange
    the searches found again is shown once. A cited exchange the searches found reports its
    match; a carried one the searches did not find has no cosine to report. Every decline
    here followed a search, so it records the nearest match.
    """
    carried = list(carried_pairs)
    carried_ids = {p.get("pair_id") for p in carried}
    pairs = carried + [m.pair for m in matches if m.pair.get("pair_id") not in carried_ids]
    prompt = build_write_prompt(message, turns, searches, pairs, playbooks, label_for,
                                reworking=reworking, carried=len(carried), docs=docs)
    sources, scenario_of = grounding_sources(pairs, playbooks)
    call_ids = {s.identifier for s in sources}
    doc_sources = grounding.from_doc_hits(docs)
    sources = sources + doc_sources

    # A decline records the NEAREST candidate for calibration (answering._decline); with
    # CURRENT_FACTS the list is recent-first, so pick it by cosine, not by position.
    nearest = max(matches, key=lambda m: m.cosine) if matches else None
    nearest_rank = (matches.index(nearest) + 1) if nearest is not None else 1

    def declined(reason: str) -> dict:
        return answering._decline(reason, nearest, nearest_rank, label_for, people)

    for attempt in range(answering.MAX_ATTEMPTS):
        left = _seconds_left(time_left)
        if attempt and left is not None and left < RETRY_NEEDS_SECONDS:
            print("[ask-naren] " + json.dumps({"event": "grounding_retry_skipped",
                                               "seconds_left": round(left, 1),
                                               "needs": RETRY_NEEDS_SECONDS}),
                  file=sys.stderr, flush=True)
            break
        started = time.perf_counter()
        _trace("write_start", attempt=attempt + 1, rework=reworking, prompt_chars=len(prompt),
               exchanges=len(pairs), playbooks=len(playbooks), sources=len(sources))
        try:
            payload, meta = await gateway.chat_json(
                prompt, model=answering.CHAT_MODEL, reasoning_effort=WRITE_REASONING_EFFORT,
                temperature=answering.TEMPERATURE, max_tokens=answering.MAX_TOKENS,
                no_cache=True)
        except GatewayReplyNotJSON:
            # A reply the lenient parser could not read (1 of 41 held-out answers on
            # 2026-11-07): a fresh generation usually parses, so it takes the second attempt
            # when there is one and the deadline fits it. Otherwise it stays a service fault.
            _trace("write_not_json", attempt=attempt + 1,
                   seconds=time.perf_counter() - started)
            left = _seconds_left(time_left)
            if (attempt + 1 < answering.MAX_ATTEMPTS
                    and (left is None or left >= RETRY_NEEDS_SECONDS)):
                continue
            raise
        _trace("write", attempt=attempt + 1, seconds=time.perf_counter() - started,
               declined=bool(payload.get("declined")),
               answer_chars=len(str(payload.get("answer") or "")),
               **({"why_chars": len(str(payload.get("why") or ""))}
                  if WRITER_STATES_THE_WHY else {}),
               cited_call=payload.get("cited_call") or "", **_usage(meta))
        if payload.get("declined"):
            return declined(answering.NO_CLOSE_MATCH)
        gate = grounding.check(payload, sources)
        if not gate.passed:
            _log_gate_failure(gate.reason, payload, sources, attempt + 1, reworking)
            continue
        if gate.corrected:
            _trace("citation_corrected", attempt=attempt + 1,
                   cited_call=payload.get("cited_call") or "",
                   actual_call=gate.source.identifier)
        verified = gate.source.payload
        from_doc = verified.get("kind") == "doc"
        if from_doc:
            # A docs passage (ADR 0020): cited as the docs page, never as a call. call_filename
            # and scenario_key are present and empty so a reader of the call shape still works.
            citation = {"kind": "docs", **_doc_ref(verified), "call_filename": "",
                        "scenario_key": ""}
            match = {}
        elif any(p is verified for p in pairs):
            citation = answering._citation(verified, label_for)
            rank = next((i for i, m in enumerate(matches, 1)
                         if m.pair.get("pair_id") == verified.get("pair_id")), None)
            match = ({"match": answering._match_info(matches[rank - 1], rank)}
                     if rank is not None else {})
        else:
            # A playbook evidence quote: it records its call, not a kb_pairs row, so there is
            # no pair_id and no cosine to report (the same rule as `answer_procedure`).
            citation = {"label": label_for(verified["call"]) or verified["call"],
                        "call_filename": verified["call"],
                        "scenario_key": scenario_of.get(id(verified), ""),
                        "expert": experts.speaker(scenario_of.get(id(verified), ""))}
            match = {}
        drawn_from = _drawn_from(payload.get("used_calls"), call_ids, label_for)
        on_docs = {}
        if docs:
            # What the answer rests on, decided here and not by the writer's prose, so the page
            # can label a docs answer reliably (ADR 0020).
            docs_used = _docs_used(payload.get("used_calls"), doc_sources,
                                   verified if from_doc else None)
            drew_calls = not from_doc or bool(drawn_from)
            drew_docs = from_doc or bool(docs_used)
            on_docs = {"basis": ("calls_and_docs" if drew_calls and drew_docs
                                 else "docs" if drew_docs else "calls"),
                       "docs_used": docs_used}
        on_age = {}
        if CURRENT_FACTS:
            expert_of_call = {str(p.get("call_filename", "")): experts.expert_of(
                p.get("scenario_key")) for p in pairs}
            for scenario_key, playbook in playbooks:
                for src in grounding_sources([], [(scenario_key, playbook)])[0]:
                    expert_of_call.setdefault(src.identifier, experts.expert_of(scenario_key))
            used = [c["call_filename"] for c in drawn_from]
            if citation.get("call_filename"):
                used.insert(0, citation["call_filename"])
            on_age = {"older_calls": _older_calls(used, expert_of_call, label_for)}
        return {"outcome": answering.ANSWERED,
                "answer": payload["answer"].strip(),
                "quote": payload["quote"].strip(),
                "citation": citation,
                **match,
                "drawn_from": drawn_from,
                **on_docs,
                **on_age}
    return declined(answering.GROUNDING_UNVERIFIED)


def carried_material(turns, pool: RetrievalPool, playbook_for=None
                     ) -> tuple[list[dict], list[tuple[str, dict]]]:
    """What the last answer rested on: its exchange, if it cited one still in the pool, and
    the whole playbook of its situation. Both empty when the thread has nothing to rework."""
    last = threads.last_answer(turns)
    if last is None or not experts.admits(last.scenario_key):
        # Someone the CSM no longer consults (unticked since, or outside a named override):
        # nothing is carried, and the rework searches whom they do consult (bug hunt,
        # 2026-12-03).
        return [], []
    pair = (pool.by_pair_id(last.pair_id, call_filename=last.call_filename)
            if last.pair_id is not None else None)
    row = playbook_for(last.scenario_key) if (playbook_for and last.scenario_key) else None
    document = (row or {}).get("playbook")
    return ([pair] if pair else []), ([(last.scenario_key, document)] if document else [])


# -- the whole path ----------------------------------------------------------------------

def _echo(response: dict, message: str, the_plan: dict, *, searched: bool = True,
          carried: bool = False) -> dict:
    return {**response, "intake": {"intent": INTENT,
                                   "retrieval_query": (" | ".join(the_plan["searches"])
                                                       if searched else ""),
                                   "situation": ("carried" if carried or not searched
                                                 else "opens"),
                                   "plan_kind": the_plan["kind"]}}


async def respond(message: str, turns, pool: RetrievalPool, gateway, *, embed_query,
                  label_for=citations.resolve_label, playbook_for=None, scenarios_for=None,
                  time_left=None, docs=None) -> dict:
    """Answer one message by planning, gathering and writing. `turns` is already trimmed.
    `docs` is the product-docs index (ADR 0020) or None, which is exactly the path before docs.
    A question the CSM asked calls only (`product_docs.choosing(False)`) takes that path too."""
    docs = product_docs.for_this_question(docs)
    token = _REQUEST_ID.set(uuid.uuid4().hex[:8])
    started = time.perf_counter()
    _trace("start", turns=len(turns), message_chars=len(message))
    try:
        result = await _respond(message, turns, pool, gateway, embed_query=embed_query,
                                label_for=label_for, playbook_for=playbook_for,
                                scenarios_for=scenarios_for, time_left=time_left, docs=docs)
        _trace("done", seconds=time.perf_counter() - started, outcome=result.get("outcome"),
               reason=result.get("reason"), plan_kind=(result.get("intake") or {}).get("plan_kind"),
               cited_pair=(result.get("citation") or {}).get("pair_id"))
        return result
    finally:
        _REQUEST_ID.reset(token)


async def _respond(message: str, turns, pool: RetrievalPool, gateway, *, embed_query,
                   label_for, playbook_for, scenarios_for, time_left, docs=None) -> dict:
    the_plan = await plan(message, turns, gateway, consulted_people(pool), loaded_people(pool),
                          docs=docs is not None)
    named = named_in_question(the_plan, pool, message)
    if named is None:
        return await _after_plan(message, turns, pool, gateway, the_plan,
                                 embed_query=embed_query, label_for=label_for,
                                 playbook_for=playbook_for, scenarios_for=scenarios_for,
                                 time_left=time_left, docs=docs)
    with experts.consulting(named):
        try:
            result = await _after_plan(message, turns, pool, gateway, the_plan,
                                       embed_query=embed_query, label_for=label_for,
                                       playbook_for=playbook_for, scenarios_for=scenarios_for,
                                       time_left=time_left, docs=docs)
            if result.get("reason") == answering.NO_CLOSE_MATCH:
                # The writer found nothing in the named people's calls. Naming them overrode
                # the ticks, so say so -- otherwise the CSM is left at a dead end.
                result = {**result, "message": result["message"] + " " + NAMED_ADVICE}
            return result
        except experts.NothingConsulted:
            # Answered HERE, while the named people are still the consult choice: the
            # route's own handler runs after it is undone and would name the ticks instead.
            return _echo(experts.nothing_consulted_decline(named=True), message, the_plan)


async def _after_plan(message: str, turns, pool: RetrievalPool, gateway, the_plan: dict, *,
                      embed_query, label_for, playbook_for, scenarios_for, time_left,
                      docs=None) -> dict:
    """Everything after the plan, under whichever consult choice applies to this question."""
    people = consulted_people(pool)
    kind = the_plan["kind"]

    if kind in (TOPICS, FREQUENCY) and scenarios_for is not None:
        scenarios = scenarios_for()
        rendered = (rendering.discovery(scenarios) if kind == TOPICS
                    else rendering.frequency(scenarios))
        return _echo(rendered, message, the_plan)
    if kind == CLARIFY and not threads.clarify_already_asked(turns, the_plan["question"]):
        return _echo(answering.clarify(the_plan["question"]), message, the_plan)
    if kind == CONVERSATION:
        # Shaped as a clarify -- no answer, quote or citation, so nothing in it can pass for
        # grounded -- and flagged so the page shows it as a reply rather than as a question
        # Ask Naren needs answered.
        return _echo({"outcome": answering.CLARIFY,
                      "question": the_plan["reply"] or conversation_fallback(people),
                      "conversational": True}, message, the_plan, searched=False)
    if kind == OUT_OF_SCOPE and people == ["Naren"] and docs is None:
        return _echo(answering.out_of_scope_decline(loaded_people(pool), people), message,
                     the_plan)
    if kind == OUT_OF_SCOPE:
        # Also when product docs are searched (ADR 0020): a product question is exactly what
        # a planner can misjudge as "not about client work".
        # SEARCHED BEFORE DECLINING when anyone but Naren is consulted (2026-12-03). Their
        # calls are largely about Joveo's products, so "not about client work" is the call a
        # planner most often gets wrong there, and a wrong decline is a dead end while a
        # search that finds nothing is still a decline -- the writer's. Costs one search and
        # one writer call on a message that really is off-topic. The plan's kind stays
        # `out_of_scope` in the echo, so a log says the planner judged it so.
        the_plan = {**fallback_plan(message), "kind": OUT_OF_SCOPE}
    elif kind == FROM_CONVERSATION:
        carried_pairs, carried_playbooks = carried_material(turns, pool, playbook_for)
        if carried_pairs or carried_playbooks:
            # Searched on the planner's backup searches (the message if it wrote none), but
            # never on the message as an extra search: a rework request ("make it shorter")
            # names no situation.
            the_plan = {**the_plan, "searches": (the_plan["searches"]
                                                 or fallback_plan(message)["searches"])}
            matches, found_playbooks, doc_hits = await gather_all(
                the_plan["searches"], pool, embed_query=embed_query,
                playbook_for=playbook_for, docs=docs)
            shown = {key for key, _ in carried_playbooks}
            playbooks = carried_playbooks + [(k, d) for k, d in found_playbooks
                                             if k not in shown]
            written = await write(message, turns, the_plan["searches"], matches, playbooks,
                                  gateway, label_for=label_for, time_left=time_left,
                                  carried_pairs=carried_pairs, reworking=True,
                                  people=people, docs=doc_hits)
            return _echo(written, message, the_plan, carried=True)
        # Nothing to rework -- no earlier answer, or one that rested on nothing still
        # available. Search instead, on the planner's backup searches if it wrote any.
        the_plan = ({**the_plan, "kind": SITUATION} if the_plan["searches"]
                    else fallback_plan(message))
    elif kind == SITUATION:
        if the_plan.get("why_search"):
            the_plan = {**the_plan, "searches": with_message(the_plan["searches"],
                                                             the_plan["why_search"])}
        if SEARCH_CSM_WORDS:
            the_plan = {**the_plan, "searches": with_message(the_plan["searches"], message)}
    else:
        # A corpus question with no scenario list, or a clarify already asked once: answer
        # the message as written rather than asking the same thing twice.
        the_plan = fallback_plan(message)

    matches, playbooks, doc_hits = await gather_all(
        the_plan["searches"], pool, embed_query=embed_query, playbook_for=playbook_for,
        docs=docs)
    written = await write(message, turns, the_plan["searches"], matches, playbooks,
                          gateway, label_for=label_for, time_left=time_left, people=people,
                          docs=doc_hits)
    return _echo(written, message, the_plan)
