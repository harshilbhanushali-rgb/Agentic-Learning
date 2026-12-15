"""The Brain MCP: lets Claude read Naren's, Prateek's and Paul's Brain to build courses.

Run by Claude Code over stdio (see brain_mcp/README.md):
    .venv/bin/python Brain/brain_mcp/server.py

Claude sits in the middle: this server for the material, Honen's own MCP for writing the
course. Nothing here is public, nothing here can write, and client names are hidden unless a
tool is asked for them (decided 2026-12-04). Joveo's published product docs (Cortex) are
searchable beside the calls, from the local store ops/chunk_cortex.py builds (2026-12-15).
"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import psycopg  # noqa: E402
from mcp.server.fastmcp import FastMCP  # noqa: E402

from brain_mcp import masking  # noqa: E402
from brain_mcp.store import (BRAIN_DIR, Brain, Embedder, NotAllowed, _env,  # noqa: E402
                             call_date, corpus_dirs, expert_of, suggested_courses, transcript)
from shared.cortex_search import DEFAULT_DB, CortexIndex  # noqa: E402

EXPERTS = {"naren": "Naren Shankar", "prateek": "Prateek Mishra", "paul": "Paul Bacon"}
THIN = 10  # a situation with fewer exchanges than this is a note, not a module
DOC_KINDS = ("content", "release-notes", "faq", "support", "api")

INSTRUCTIONS = """\
This server reads the Brain: what Joveo's experts actually said on recorded client calls.
Naren Shankar's calls are mostly onboarding and implementation (feeds, ATS, tracking, budgets).
Prateek Mishra's and Paul Bacon's cover AI products (screening, chatbots, AI interviews,
messaging, scheduling), partners and pricing. It is the source material for training courses,
usually built in Honen through Honen's own MCP.

How the material is organised: a SITUATION is a kind of client moment (e.g. setting up UTM
tracking). Each has a PLAYBOOK (the expert's usual arc, key moves with quotes, their own
phrases, and pitfalls) and many EXCHANGES (what the client said, what the expert replied,
word for word). Any exchange can be opened in its full call with get_call_context.

Beside the calls are Joveo's PRODUCT DOCS (search_docs, list_doc_products): the official,
published documentation of each product. The two answer different questions. The docs say what
a product does, is called and includes, as Joveo states it now, and may be newer than any call;
the exchanges say how an expert handled a real client. Where they disagree about the product,
follow the docs and say so; for how to handle the client, follow the expert. A docs hit with
release_notes=true describes a launch as of its date and is not updated afterwards: teach it as
"at launch", not as the current state. Cite every docs fact by its page url in the course's
notes, the way exchanges are cited by pair_id.

Principles:
- Shape the course from what the person asks for. Choose the situations yourself with
  list_situations and search_exchanges. suggest_courses is an optional catalogue: offer it only
  when the person is unsure what to build or asks for ideas, and never treat it as required.
- Before creating a course in Honen, look at the courses Honen already has, so nothing is built
  twice.
- Teach only what the material shows. Every lesson and quiz answer should rest on retrieved
  quotes; keep their pair_id / call_ref in the course's notes so a reviewer can trace them.
  Where the material is silent, say so rather than filling the gap.
- Weigh the evidence. A move backed by one client is an example, not a rule. A situation with
  few exchanges (thin=true) is a short note, not a module. The calls span 2023-2026, so prices,
  fees, numbers and product availability may be out of date: mark them for a human to check.
- Pitfalls make good wrong answers for quizzes; real client lines make good scenario prompts,
  with the expert's actual reply as the model answer.
- Transcripts are machine-transcribed speech ("Jovio" is Joveo). Clean the wording when
  teaching; never change the meaning of a quote you attribute.
- Client names are hidden ([client], [name], [email]) by default, and that hiding is best
  effort. Content going to Honen must stay masked; reread it for any client name that slipped
  through before publishing. show_client_names is for the person's own understanding only.
"""

mcp = FastMCP("brain", instructions=INSTRUCTIONS)

_brain: Brain | None = None
_masker = None
_embedder: Embedder | None = None
_docs: CortexIndex | None = None


def brain() -> Brain:
    global _brain
    if _brain is None:
        _brain = Brain()
    return _brain


def mask(show_client_names: bool):
    global _masker
    if show_client_names:
        return masking.NoMasking()
    if _masker is None:
        files, accounts = brain().masking_seeds()
        _masker = masking.from_corpus(corpus_dirs(), vocabulary=brain().live_keys(),
                                      filenames=files, domains=accounts,
                                      cache=BRAIN_DIR / ".brain_mcp_cache.json")
    return _masker


def embed(text: str) -> list[float]:
    """One query vector on the personal key; the same one serves exchanges and docs."""
    global _embedder
    if _embedder is None:
        _embedder = Embedder()
    return _embedder.embed(text)


def docs() -> CortexIndex:
    """The product docs store, loaded once. CORTEX_CHUNKS_DB (environment or Brain/.env)
    overrides the default, Brain/cortex_kb/chunks.db of this checkout."""
    global _docs
    if _docs is None:
        path = Path(_env().get("CORTEX_CHUNKS_DB") or DEFAULT_DB)
        hint = ("build it with `python ops/chunk_cortex.py` from Brain/ (after ops/sync_cortex.py), "
                "or point CORTEX_CHUNKS_DB at an existing chunks.db")
        if not path.is_file():
            raise NotAllowed(f"no product docs store at {path}; {hint}")
        try:
            _docs = CortexIndex.load(path)
        except (sqlite3.Error, RuntimeError) as e:
            raise NotAllowed(f"the product docs store at {path} cannot be read ({e}); {hint}") \
                from None
    return _docs


def _check_expert(expert: str | None) -> str | None:
    if expert is None or expert == "":
        return None
    key = expert.strip().lower()
    if key not in EXPERTS:
        raise NotAllowed(f"expert must be one of {', '.join(EXPERTS)}")
    return key


def _require_live(situation: str) -> None:
    """A typo must be an error, never an empty list Claude reads as "the calls are silent";
    and a sink topic or an old playbook's situation is never material for a course."""
    if not brain().is_live(situation):
        raise NotAllowed(f"no live situation {situation!r}; see list_situations")


def _exchange(row: dict, m, score_name: str | None = None) -> dict:
    key = row["scenario_key"]
    out = {
        "pair_id": row["pair_id"],
        "call_ref": row["call_id"],
        "call_date": call_date(row["filename"]),
        "situation": key,
        "expert": EXPERTS[expert_of(key)],
        "client_said": m.text(row["trigger_text"]),
        "expert_replied": m.text(row["response_text"]),
    }
    if score_name and row.get(score_name) is not None:
        out[score_name] = round(float(row[score_name]), 3)
    return out


@mcp.tool()
def list_situations(expert: str | None = None, min_calls: int = 0) -> list[dict]:
    """Every situation the Brain can teach (coachable, with a live playbook), most common first.

    Use it to pick the situations for a course. expert: naren | prateek | paul, or omit for all.
    calls = how many recorded calls it came up in (the honest measure of how common it is);
    exchanges = how many client/expert exchanges are filed under it; thin = too few exchanges
    for a full module."""
    who = _check_expert(expert)
    m = mask(False)
    out = []
    for r in brain().situations():
        key = r["scenario_key"]
        if (who and expert_of(key) != who) or r["support_calls"] < min_calls:
            continue
        out.append({"situation": key, "expert": EXPERTS[expert_of(key)],
                    "summary": m.text(r["business_description"]), "calls": r["support_calls"],
                    "exchanges": r["exchanges"], "bloom_level": r["bloom_level"],
                    "thin": r["exchanges"] < THIN})
    return out


@mcp.tool()
def get_situation(situation: str, show_client_names: bool = False) -> dict:
    """One situation in full: what it is, the skills it needs, and its playbook -- the
    expert's usual arc, key moves (each with real quotes as evidence), signature phrases and
    pitfalls. Each key move says how many different clients its evidence comes from;
    one_client_only=true means teach it as an example, not a rule."""
    r = brain().situation(situation)
    if r is None:
        raise NotAllowed(f"no live situation {situation!r}; see list_situations")
    moves = []
    for mv in r["key_moves"] or []:
        clients = {e.get("account") for e in mv.get("evidence") or [] if e.get("account")}
        # No account recorded on any quote is UNKNOWN provenance, not "one client".
        moves.append({**mv, "evidence_clients": len(clients) or None,
                      "one_client_only": (len(clients) == 1) if clients else None})
    m = mask(show_client_names)
    return m.obj({
        "situation": r["scenario_key"], "expert": EXPERTS[expert_of(r["scenario_key"])],
        "summary": r["business_description"], "recognise_it_by": r["situation_signature"],
        "keyphrases": r["keyphrases"], "soft_skills": r["soft_skills"],
        "bloom_level": r["bloom_level"], "calls": r["support_calls"],
        "playbook": {"arc": r["arc"], "key_moves": moves,
                     "signature_language": r["signature_language"],
                     "pitfalls_and_variants": r["pitfalls_and_variants"],
                     "evidence_quotes": r["n_evidence"]},
    })


@mcp.tool()
def get_exchanges(situation: str, limit: int = 15, offset: int = 0,
                  show_client_names: bool = False) -> list[dict]:
    """Real exchanges filed under one situation: what the client said and what the expert
    replied, word for word. Most typical first (nearest the situation's centre), so the
    clearest examples come before stragglers. Page with offset."""
    _require_live(situation)
    limit = max(1, min(int(limit), 50))
    rows = brain().exchanges_by_typicality(situation, limit, max(0, int(offset)))
    m = mask(show_client_names)
    return [_exchange(r, m, "typicality") for r in rows]


@mcp.tool()
def search_exchanges(query: str, expert: str | None = None, situation: str | None = None,
                     limit: int = 10, search_mode: str = "meaning",
                     show_client_names: bool = False) -> list[dict]:
    """Find exchanges about anything, across every live situation.

    search_mode="meaning" (default) finds exchanges about the same thing however it is worded;
    it costs one call on the personal gateway key. search_mode="words" matches the exact words,
    free. Narrow with expert (naren | prateek | paul) and/or situation."""
    who = _check_expert(expert)
    if situation:
        _require_live(situation)
        if who and expert_of(situation) != who:
            raise NotAllowed(f"{situation!r} is {EXPERTS[expert_of(situation)]}'s situation, "
                             f"not {EXPERTS[who]}'s")
    keys = [k for k in brain().live_keys()
            if (not who or expert_of(k) == who) and (not situation or k == situation)]
    limit = max(1, min(int(limit), 50))
    m = mask(show_client_names)
    if search_mode == "words":
        return [_exchange(r, m) for r in brain().search_words(query, keys, limit)]
    if search_mode != "meaning":
        raise NotAllowed("search_mode must be 'meaning' or 'words'")
    rows = brain().search(embed(query), keys, limit)
    return [_exchange(r, m, "similarity") for r in rows]


@mcp.tool()
def search_docs(query: str, product: str | None = None, kind: str | None = None,
                limit: int = 8) -> list[dict]:
    """Search Joveo's published product docs by meaning: what a product does and how it is set
    up, officially. One call on the personal gateway key.

    product: a project slug or product name from list_doc_products (e.g. "ai-scheduling" or
    "AI Scheduling"); omit for all. kind: content | release-notes | faq | support | api; omit
    for all. Each hit gives its product, page title, section, chunk_type (section |
    faq_question | api_endpoint), page_kind, the text, the page url to cite, and similarity.
    A release-notes hit says release_notes=true with page_updated_at: it describes a launch
    and is not updated afterwards."""
    if not (query or "").strip():
        raise NotAllowed("search needs some words")
    index = docs()
    projects = None
    if product:
        want = product.strip().lower()
        projects = sorted({p for p, name, _ in index.products()
                           if want in (p.lower(), (name or "").lower())})
        if not projects:
            raise NotAllowed(f"no product {product!r} in the docs; see list_doc_products")
    kind = (kind or "").strip().lower() or None
    if kind is not None and kind not in DOC_KINDS:
        raise NotAllowed(f"kind must be one of {', '.join(DOC_KINDS)}")
    limit = max(1, min(int(limit), 30))
    hits = index.search(embed(query), k=limit, projects=projects, kinds=[kind] if kind else None)
    # NOT masked, deliberately: these are Joveo's own published docs, not client calls, so
    # they name no client; masking would only blank product, partner and feature names.
    out = []
    for h in hits:
        hit = {"product": h.product_name or h.project, "project": h.project, "title": h.title,
               "section": h.section or None, "chunk_type": h.chunk_type,
               "page_kind": h.page_kind, "text": h.text, "url": h.url,
               "similarity": round(h.score, 3)}
        if h.page_kind == "release-notes":
            hit["release_notes"] = True
            hit["page_updated_at"] = h.page_updated_at
        out.append(hit)
    return out


@mcp.tool()
def list_doc_products() -> list[dict]:
    """Every product in the product docs, with how many searchable chunks it has in all and
    by page kind. Use it to see what the docs cover and to pick search_docs' product filter."""
    by: dict[str, dict] = {}
    for (project, name, page_kind), n in docs().products().items():
        p = by.setdefault(project, {"product": name or project, "project": project,
                                    "chunks": 0, "by_kind": {}})
        p["chunks"] += n
        p["by_kind"][page_kind or "unknown"] = p["by_kind"].get(page_kind or "unknown", 0) + n
    return sorted(by.values(), key=lambda p: -p["chunks"])


@mcp.tool()
def get_call_context(pair_id: int, lines_before: int = 6, lines_after: int = 10,
                     show_client_names: bool = False) -> dict:
    """The conversation around one exchange, from the full call transcript: what led up to the
    client's line and how the expert carried on. Use it for case studies and to check that a
    quote means what it seems to. Client speakers are labelled Client 1, Client 2..."""
    row = brain().exchange(int(pair_id))
    if row is None or not brain().is_live(row["scenario_key"] or ""):
        raise NotAllowed(f"no exchange {pair_id} in a live situation")
    expert = expert_of(row["scenario_key"])
    lines = transcript(row["filename"], expert)
    if lines is None:
        raise NotAllowed("that call's transcript is not on this machine")
    at = row["turn_index"]
    lo, hi = max(0, at - max(0, lines_before)), min(len(lines), at + max(0, lines_after) + 1)
    m = mask(show_client_names)
    clients: dict[str, str] = {}
    out = []
    for ln in lines[lo:hi]:
        if ln.role == "expert":
            who = EXPERTS[expert]
        elif ln.role == "joveo" and not show_client_names:
            who = "Joveo colleague"  # a course has no reason to name one
        elif ln.role == "client" and not show_client_names:
            who = clients.setdefault(ln.speaker, f"Client {len(clients) + 1}")
        else:
            who = ln.speaker if show_client_names else "Other"
        out.append({"line": ln.index, "speaker": who, "text": m.text(ln.text),
                    **({"this_exchange_starts_here": True} if ln.index == at else {})})
    return {"pair_id": row["pair_id"], "call_ref": row["call_id"],
            "call_date": call_date(row["filename"]), "situation": row["scenario_key"],
            "lines": out}


@mcp.tool()
def suggest_courses() -> dict:
    """OPTIONAL: a ready-made catalogue of 13 suggested courses grouping all live situations.
    Use only when the person is unsure what course to build or asks for ideas -- otherwise
    shape the course from their request. Each suggestion lists its situations with how often
    they come up."""
    catalogue = suggested_courses()
    if catalogue is None:
        return {"note": "No suggested-courses file (Brain/buckets.yaml) on this machine. Shape "
                        "the course from the request, or propose a grouping from "
                        "list_situations.", "courses": {}}
    stats = {r["scenario_key"]: r for r in brain().situations()}
    out = {}
    for key, b in catalogue.items():
        sits = [{"situation": s, "expert": EXPERTS[expert_of(s)],
                 "calls": stats[s]["support_calls"] if s in stats else None,
                 "thin": (stats[s]["exchanges"] < THIN) if s in stats else None}
                for s in b["situations"]]
        out[key] = {"title": b["title"], "outcome": b["outcome"],
                    "calls": sum(x["calls"] or 0 for x in sits), "situations": sits}
    return {"note": "Suggestions only -- not required.", "courses": out}


@mcp.tool()
def run_readonly_sql(sql: str, limit: int = 100, show_client_names: bool = False) -> dict:
    """For exploring only, when no other tool answers the question. One SELECT against the
    Brain (schema `brain`: scenarios, playbooks, kb_pairs, calls, trigger_vectors, brain_meta,
    primary_topics). Read-only. Beware: kb_pairs includes non-coachable sink topics -- join
    scenarios and filter is_coachable, and use playbooks.status = 'live'."""
    m = mask(show_client_names)
    try:
        cols, rows, more = brain().readonly_sql(sql, max(1, min(int(limit), 500)))
    except psycopg.Error as e:
        # Postgres quotes the offending VALUE in its errors ("invalid input syntax for type
        # integer: <a client's words>"), so the message is masked like any other output and
        # its detail line is never passed on.
        primary = getattr(getattr(e, "diag", None), "message_primary", None) or "query failed"
        raise NotAllowed(m.text(primary)) from None
    return {"columns": m.obj(cols), "rows": [m.obj(r) for r in rows], "truncated": more}


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
