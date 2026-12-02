# Adding Prateek and Paul to the Brain — plan (2026-12-02)

## Goal

Ask Naren answers from Prateek's and Paul's calls as well as Naren's, so it covers the
agentic and product side KJ asked for (stand-up, 1 Dec). The same mechanism later adds new
calls for any expert, which is how the Brain stays fresh.

## Status (2026-12-02, ~14:05 IST)

Evidence for every number here: `Brain/docs/findings/expert-brains-corpus-and-paul.md`.

| Step | Paul | Prateek |
|---|---|---|
| 0 worktree `../CS-platform-experts`, branch `feat/expert-brains` | done | done |
| 1 registry (`experts.yaml`) | done | done |
| 2 fetch + clean + promote | done: 88 → **63** calls | done: 825 → 649 → **550** calls (99 hiring rounds removed) |
| 3 Layer A (embed → cluster → adjudicate) | done: 59 clusters → **20 coachable** topics | done: 354 clusters → 56 coachable, **5 retired** (built from hiring rounds) → **51** |
| 4 Layer B (artifacts only) | done: **804** exchanges, 403 coachable, sink 49.9% | done: **6,374** exchanges, 3,547 coachable, sink 44.4% |
| 5 Layer C (`ops/expert_layer_c.py`) | done: **20/20** playbooks, 68 moves, 0 collapsed, 44 chat calls | done: **51/51** playbooks, 187 moves, 0 collapsed, 134 chat calls (5 shards, merged) |
| 6 schema: `expert` column on calls/scenarios/kb_pairs | done on **staging** (added by the loader; `db/schema.sql` carries it) | done on staging |
| 7 additive loader `ops/add_expert_to_brain.py` | **on staging** 2026-12-02 16:08: 54 topics, 804 exchanges + vectors, 20 playbooks | **on staging**: 316 topics, 6,363 exchanges + vectors (11 skipped: Naren already holds that call+turn), 51 playbooks |
| 8 Ask Naren names whose answer it is | done in code (not deployed): every live prompt, the citation (`expert`), the site's labels; Naren-only prompts byte-identical (checked against the previous commit) | |
| 9 measure on staging | **done 2026-12-02**: golden 21/20 with vs 16/17 without (no regression); expert set 11–1–2 for with-experts (findings §4c) | |
| 10 into production | `POST /admin/setup/experts` built (the existing setup route; README "Adding another expert to production"); rehearsed 2026-12-02 on a scratch database made like production: 7,167 exchanges + vectors, 71 playbooks in 72s, Naren identical, second run refused. Bug hunt: lock timeout, prefix check, time-zone-proof fingerprint added. Not deployed | |
| 8b "Consult" picker (operator, 2026-12-02 evening) | built: any combination of Naren/Prateek/Paul above the question box, remembered per browser; `experts` in the request; the search is narrowed in the database query; topic lists follow it; ticking only people with nothing close is a decline. Follow-ups keep the earlier answer's source even if the ticks change. Bundled into the same release as step 10 (operator's call) | |
| 11–12 | not started | |

Nothing has been written to any database. Steps 0–5 are committed on `feat/expert-brains`
(not pushed). Artifacts `pbf_paul_*`, `pbf_prateek_*` (incl. shard files) are copied to the main
checkout's `Brain/artifacts/` (cmp-verified).

**Quality signal to decide on before loading (not a gate; rules were kept unchanged on purpose):**
single-account moves — a move whose quotes all come from one client — are Paul **53%**, Prateek
**30%**, against **8.6%** for Naren's live Brain. Small corpora give thin topics (Paul 5 and
Prateek 4 topics with <5 exchanges still got 3-move playbooks). Options for the operator: load
as is; or drop/mark playbooks whose moves are mostly single-account. See findings §4b.

**How Layer C ran (2026-12-02 12:40–13:56):** Paul on the shared key (27 min). Prateek as 5
shards `--shard i/5 --gateway-key personal --max-parallel 1`, then `--merge 5`. The personal
key allows **100 requests per window**: 5 shards topping up embeddings at once got HTTP 429
x4 and 3 of 5 shards died in selection; re-run with selection one shard at a time (synthesis in
parallel) and all finished. Lesson: on the personal key, never run embedding top-ups in parallel.
`--merge` refuses shards built from different layer_b/scenarios inputs and refuses unless the
shards cover exactly the coachable topics (both added after the bug hunt).

Steps 6–7 (2026-12-02 afternoon): the operator chose to load as is on staging and let the
golden/expert question sets decide the single-account question. Staging = the RDS
`coder_roam_duct` (reached via `ASK_NAREN_MIGRATE_URL`), holding the bridge-v3 copy; production
(`coder_pets_tray`) untouched. **Deviation from the plan:** no migration `0004`. Migrations run
before `brain.*` tables exist on a fresh database (see 0002's note), so the column lives in
`db/schema.sql` (ALTER … IF NOT EXISTS) and the loader adds it itself. The loader's `plan` is a
full rehearsal inside a transaction that is rolled back; Naren's fingerprint (counts +
checksums of his calls, topics, exchanges, vector ids, playbooks, brain_meta) was identical
before and after every run. Undo: `ops/add_expert_to_brain.py remove --expert X --yes`.
Vectors all came from the local cache (no embedding spend). A running Ask Naren must be
restarted to see the experts.

Step 8 as built: the speaker is read off the topic key's prefix (`ask_naren/experts.py`), not
the new column, so the code is safe on production before production has the column. Every live
prompt names each reply's speaker; a prompt whose material is all Naren's is unchanged byte for
byte. Decline texts name the expert when the nearest exchange was theirs. "Most common
situations" ranks Naren's topics only (each expert's counts are over their own corpus). Left,
low: the site's stored one-line replies for rendered plays ("Showed the order Naren runs it
in", `frontend/src/lib/thread.ts` RENDERED_REPLIES) still say Naren for an expert's play; the
static help/decline copy on the site still says "Naren's calls".

## HANDOFF (2026-12-03) -- read this first in a new chat

**Production is live with Prateek and Paul** (coder-pets-tray #62, #63, #64, #65 merged):
`GET https://ask-naren-be.prod.joveo.com/verify` = 11,124 answerable exchanges (Naren 7,182 +
experts), `/admin/setup` = 404 (off again). Nten shows the "Answer from" chips (Naren / Prateek /
Paul, any combination), every answer names whose calls it rests on, and product/AI questions
reach Prateek (the planner fix, 2838a42). Upstream: `feat/expert-brains` (PR
harshilbhanushali-rgb/Agentic-Learning#65 into work/ask-naren, open), worktree
`../CS-platform-experts`.

**THE NEXT TASK: the quote box picks weak quotes.** On "tell me about the llm architecture and
context training…" production answered well from ~12 of Prateek's exchanges + his playbook, but
the quote shown ("What Prateek said on the call") was an aside -- "I'm not the best person, but
we do use pipe cut [Pipecat], but that is more for the interviewer product" -- while "our
primary, I would say, 80% is Gemini" was in the same material. The grounding gate proves a
quote is REAL (verbatim), never that it is the line the answer most rests on. Known failure
mode: `ask-naren/docs/findings/answer-failure-modes.md`. Operator chose option 1: tighten the
writer's quote rule as a PRINCIPLE (the quote must back the answer's central claim, never an
aside) in `Brain/ask_naren/composing.py` `build_write_prompt` (the `"quote"` key). Rules that
bind the change:
- Prompts state principles, never enumerated cases (memory: prompts-state-principles-not-cases).
- One job per LLM call: if a check is needed later, it is a SEPARATE call (option 3), not more
  context in the writer.
- Keep a Naren-only prompt's other text unchanged except this rule; re-measure.
- MEASURE before shipping: quote relevance, blind, before vs after, on Naren's golden set (2 runs
  each) and the 14 expert questions (`ask-naren/golden/experts-2026-12-02.json`), plus the golden
  pass/partial/fail score must not drop (release bar 16; current 21/22).

**How to test (all local, staging, personal key):**
1. `cd Brain && PYTHONPATH=$PWD ../../CS-platform/.venv/bin/python ops/serve_staging_local.py`
   (background; ready at "Application startup complete"; pool 11,124).
2. `python ask-naren/audit/live_conversation/converse.py <set.json> <runs-dir>/<name>.json`
   -- runs go under the main checkout's `ask-naren/golden/recordings/runs/` (git-ignored: client
   names; the repo is PUBLIC).
3. `ask-naren/golden/mask_names.py` the runs, `build_blind_packet.py` (golden) or
   `build_xset_packet.py` (pairwise), `mask_names.py --packet`, ONE blind reader subagent on
   Sonnet, then `score_blind_packet.py`. For quote relevance, ask the reader a separate
   per-answer question: does the quote support the answer's main claim (yes / partly / no)?
4. Ship: commit upstream, `ops/sync_to_deploy.py --deploy <a coder-pets-tray worktree on a
   fix/<name> branch from origin/release> --apply`, run ask-naren pytest + web app vitest/tsc
   there, push, PR into `release`; the operator merges. A merge that touches `ask-naren/` redeploys
   the backend (a README-only PR is how the operator restarts it); confirm with /verify.

**Still open, lower priority:** the single-client-moves question (Paul 53%, Prateek 30%, Naren 9%;
no harm seen in tests); site copy that still says "Naren's calls" (help card, decline notices,
RENDERED_REPLIES in frontend/src/lib/thread.ts); experts' call labels show raw filenames
(`SIDECAR_DIRS` in ops/serve_ask_naren.py lacks recordings_experts); follow-ups keep the earlier
answer's source when the ticks change; Paul has few exchanges (rarely cited); the noise-topic
(sink) fix (Deferred section below); Naren's ~75-80 calls since Aug 2026. Merged worktrees
`../coder-pets-tray-{experts,setup-off,restart,chips}` can be removed.

## Expert-gaps fixes (2026-12-03) -- one PR, one commit per group

The audit of 2026-12-03 found places where code still assumed a Naren-only Brain (B1-B9), plus
the weak-quote problem (A). The operator asked for all of them in ONE PR with several commits.
A (the quote rule in `build_write_prompt`) is done and measured by a separate session in the
same worktree; everything else is here. Measurement and bug-hunt results are appended below
once run.

### Group 1 -- B1, B2, B3, B5

- **B1, the out-of-scope decline.** `answering.out_of_scope_decline(loaded, consulted)`
  replaces the fixed text whenever anyone besides Naren is loaded:
  - a Brain with only Naren: the old text, unchanged;
  - someone loaded but not ticked: says who, and to tick them;
  - everyone ticked: asks for the client situation and claims nothing about products.
  In `composing._respond`, when the planner says `out_of_scope` but someone other than Naren
  is ticked, the message is SEARCHED anyway and the writer declines if nothing fits (cost:
  one search and one writer call on a truly off-topic message). The echo keeps
  `plan_kind: out_of_scope`. Because the stored decline no longer says "cannot answer product
  questions ... rewording will not help", later turns in the thread are no longer told that.
  The page's out-of-scope hint (`DeclineNotice.tsx`) dropped "rewording will not help" too.
- **B2, "what comes up most?" with several people ticked.** `rendering.frequency` ranks each
  person's topics on their own (share of their own calls) and the lists take turns, Naren
  first; someone with fewer topics leaves their slots to the others. Naren alone and one
  expert alone rank as before. The page shows "N of Paul's calls" when the list mixes people.
- **B3, the picker follows who is loaded.**
  - Service: `GET /experts` -> `{experts: [{key, name, exchanges}]}` from the loaded pool
    (`experts.roster`), no slot, no database; `/verify` adds `answerable_pairs_by_expert`.
  - Site: `ask-naren/page.tsx` asks for it server-side (`src/server/experts.ts`, same host
    gate as the proxy, 2s timeout, success cached 5 min). Chips only for loaded experts; no
    picker when one person is loaded; a remembered choice of someone not loaded is dropped.
    If the service cannot say, the chips are the full set, as before.
- **B5, the legacy intake (only live with `COMPOSE` off).** `intake.build_prompt(...,
  people=)`: with anyone besides Naren consulted it opens with the planner's intro and narrows
  `out_of_scope` to "not about client work or Joveo's products at all". Naren alone: the prompt
  is byte-identical to before (checked against HEAD for empty and non-empty threads, with and
  without `rewrite`). Its decline uses B1's message.
- Tests: `Brain/tests/test_ask_naren_expert_gaps.py`, `frontend/src/server/experts.test.ts`,
  additions in `consult.test.ts`, `AskNaren.test.tsx`, `RenderedAnswer.test.tsx`.
- Staging checks: `ask-naren/golden/experts-gaps-2026-12-03.json` (group 2, B8), run with
  `converse.py`, which now takes `experts` per conversation or per message, and the URL from
  `ASK_NAREN_URL`.

### Group 2 -- B4, B8

- **B4, naming a person narrows to them.** When more than one person is loaded, the planner's
  JSON gains `experts`: the people the CSM asks for in particular (`composing.plan_schema`,
  `build_plan_prompt(..., loaded=)`). `composing.named_in_question` turns that into a consult
  choice for this question only, applied like the picker and OVER it ("how would Paul handle
  X" with only Naren ticked is answered from Paul). Naren's name alone narrows nothing -- the
  tool is called Ask Naren and "how would Naren reply" is how CSMs address it. Only loaded
  people count. "What does Prateek cover?" lists only his topics. If nothing of a named
  person's is close, the decline says to ask without naming them (`experts.
  nothing_consulted_decline(named=True)`). With one person loaded, the planner's prompt and
  schema are byte-identical to before (checked against HEAD). With several, every planner
  prompt changes (the field and one line) -- covered by the golden re-measure.
- **B8, the eval.** `ask-naren/golden/experts-gaps-2026-12-03.json`: the incident question
  asked bare, bare product questions, runs with only Naren ticked, naming a person, "what
  comes up most" with everyone; each case states what to `expect`. Documented in
  `ask-naren/golden/README.md`.

### Group 3 -- B6, B7, B9

- **B6, starters.** `CoverageStarters` topics carry `who`; a topic shows only when someone
  whose calls cover it is ticked. New "AI products" topic (Prateek, Paul) from their
  best-supported topics: interview scheduling and calendars (97 + 12 calls), AI chatbot
  pre-screening (64), pricing (44 + 12).
- **B7, call labels.** `ops/serve_ask_naren.py` reads sidecars from `recordings_experts/<x>/`
  too (`EXPERT_SIDECAR_ROOT`), so experts' UUID calls name their account and
  `where_else_seen` covers them. `citations.resolve_label(..., account_first=True)` -- set only
  for calls that are an expert's and not Naren's -- puts the sidecar's account before a dated
  call whose filename names none ("Avature · Patrick York And Craig Fisher · 12 February
  2025"). Measured locally: 349 of Prateek's 550 call labels gain an account; 0 of Naren's
  1,697 calls change label or account. PRODUCTION NEEDS the sidecars copied into the deploy
  repo (`ask-naren/recordings_experts/<x>/*.speakers.json`) and the same change in its own
  `serve_ask_naren.py`, which the sync does not write.
- **B9, wording.**
  - Service: a writer decline names whose calls were searched ("No close match in Naren,
    Paul and Prateek's calls"); Naren alone keeps his text (`answering._decline_message(...,
    people)`). The conversation fallback names them too (`composing.conversation_fallback`).
  - Site: sidebar subtitle and page description "Answers from real client calls"; help card
    neutral; empty-page line names Prateek's/Paul's ground when they are loaded (Naren-only
    text unchanged); follow-up hint "search the calls again"; the stored replies for
    sequence/phrasing/improve no longer say Naren (mirrored in `converse.py`).
  - Not changed: the legacy (non-COMPOSE) path's declines and the product name "Ask Naren".

### Measured on staging (2026-12-03, personal key, :8788, all of B plus A's quote rule loaded)

Runs are in the main checkout's git-ignored `ask-naren/golden/recordings/runs/`
(`gaps-2026-12-03.*`, `gaps-golden-run{1,2}.*`, `gaps-ab/`).

- `GET /experts`: Naren 7,182, Paul 403, Prateek 3,539 (sum 11,124 = the pool). `/verify`: all
  checks pass, `answerable_pairs_by_expert` the same three numbers.
- The 14 checks in `experts-gaps-2026-12-03.json`, all as expected:
  - G01 (the incident, bare): answered from Prateek; the quote is his "we don't train anything"
    line, the answer's central claim.
  - G02: Naren only -> decline naming Paul and Prateek to tick; the SAME thread with everyone
    -> answered from Prateek (the stored decline no longer poisons the re-ask).
  - G03, G04, G06: answered from Prateek. G07 (off-topic, everyone): planner said out_of_scope,
    searched, writer declined, "No close match in Naren, Paul and Prateek's calls".
    G08 (off-topic, Naren only): no search, decline names whom to tick.
  - G09: what comes up most, everyone: Naren, Paul, Prateek in turn x4. G10 (Naren only): 12
    of Naren's. G11: "How would Paul..." -> Paul. G12: naming Prateek with only Naren ticked
    -> Prateek. G13: "What does Prateek cover?" -> his topics only. G14: naming Naren ->
    answered, not narrowed.
  - Seen, not caused here: G05 (a credit-pricing question, Naren only) was answered from
    Naren's calls about job-board PUBLISHER credits, presented as "our pricing" -- the known
    right-topic-different-question failure (`ask-naren/docs/findings/answer-failure-modes.md`).
- Golden set, 2 runs, blind Sonnet reader, names masked:
  - Read 1 (baseline + B runs): calibration passed (2 off, the usual 01/05); B 19/22 and
    19/22, 0 fails. Below the 21 recorded on 2026-12-02 -- but the other session's read the
    same day graded HEAD's runs 19/22 too, so that reader was stricter, not the code worse.
  - Read 2, ONE packet with HEAD's two runs (the quote session's before-runs) and B's two:
    calibration passed (2 off); B 17 + 19 = 36, HEAD 19 + 18 = 37, 0 fails anywhere. B's
    two lower grades (06, 11 in run 1) passed in its other run and in both HEAD runs:
    run-to-run variance. Release bar (16) met by every run.

### Bug hunt (2026-12-03, one subagent, read-only) and what was done

No crash, contextvar leak or ordering fault; the page's `available`/`consult` state has no
effect loop or hydration mismatch; an old or down service gives the full chips. Findings:
1. The deploy repo's own `serve_ask_naren.py` uses `experts.roster`, `serve(experts=)` and
   `resolve_label(account_first=)`: it must ship WITH the synced `ask_naren/` (it does, one PR).
   The expert-folder filter (`isalpha`/`islower`: skip `prateek_pull`-style working folders)
   is now committed upstream too.
2. FIXED. A no-match from the WRITER for a named person said nothing about the naming override;
   `composing.NAMED_ADVICE` is now appended to any no-match decline under a named override.
3. FIXED. A planner-named person now counts only if the name is in THIS message
   (`named_in_question(..., message)`), so a model guess or an earlier turn cannot override
   the ticks.
4. ACCEPTED, deliberate: the site copy (help card, sidebar, decline hints) changed for every
   deployment, Naren-only included, and the stored replies for sequence/phrasing/improve
   changed text (only pre-COMPOSE threads hold those turns).
5. ACCEPTED, low: while the service host hangs (rather than refusing), a page load can wait
   up to the 5s `/health` probe once per 30s before falling back to the full chips.
- Older, made easier to hit by B4, FIXED: `carried_material` ignored the consult choice; a
  rework now carries nothing from someone not consulted and searches instead.

## Decisions taken (2026-12-01/02)

- **Additive only.** Naren's rows are never changed or deleted; every added row is tagged with its
  expert; undo is one delete.
- **One Brain, one search, separate topic maps per expert** — no "which brain" routing step.
- **Product and agentic Q&A count as answerable** for Prateek and Paul. The live prompt already
  does this (it never names Naren); Paul's map confirmed it. No prompt changes.
- **Comparing a new map with Naren's is a separate last step (12)**, not extra context in the
  topic-judging call — one job per LLM call.
- **Cleaning filters stay exactly Naren's.** The interview filter is NOT changed for experts (it
  drops 5 of Prateek's AI-interviewer demo calls); the 21 email-less "internal" client calls stay
  out.
- **Hiring rounds an expert runs are removed (experts only)** — 99 of Prateek's kept calls were
  his SDE/designer hiring interviews (candidate gmail passed Naren's funnel), 12.6% of his
  exchanges. Decided autonomously overnight (operator asleep); the first build is kept as
  `*_v1hiring.json`. Prateek 649 → 550 calls. Evidence: findings §3a.
- **Expert extraction uses backchannel bridging**, as the live bridge-v3 Brain does. That code
  was uncommitted in the main checkout and is now on this branch.
- **Gateway: full speed (6 workers) straight through**, accepting a slower morning for CSMs while
  Prateek embeds.
- **Layer C uses Naren's rules unchanged (operator, 2026-12-02):** every coachable topic is
  attempted, no extra exchange/account threshold; collapsed documents are excluded as for him.
  `ops/expert_layer_c.py` swaps only the three Naren-wired inputs (exchanges from
  `<x>_layer_b.json`, accounts from the expert's rosters, topic text from `<x>_scenarios.json`
  instead of the LIVE database) and forbids any database connection in-process. Measured for
  context: topics with >=20 exchanges from >=5 accounts are 37/51 (Prateek) and 5/20 (Paul).
- **Order (operator, 2026-12-02): build the whole thing first, then tests and golden sets, and
  only then the noise-topic fix** (§"Deferred" below).

## The rule this plan is built around

**Nothing that exists today is changed or deleted.** Naren's 13,146 exchanges, 279 topics
(49 coachable) and 49 playbooks stay byte-for-byte as they are. Every step below only ADDS
rows, and every added row is tagged with its expert, so the whole change can be undone with
one delete (`remove prateek`).

Two existing tools would break this rule if reused as they are, and are NOT used:

- `ops/ship_union_taxonomy.py` replaces the whole topic map (it deletes children first).
- `ops/copy_brain_to_rds.py --replace` and `POST /admin/setup/brain` replace or only fill an
  empty Brain.

## What we measured first (2026-12-01/02, read-only)

| | calls with transcript | speaks in | est. exchanges | Naren's Brain |
|---|---|---|---|---|
| Prateek | 1,115 | 75% | ~10,000 | 13,146 |
| Paul | 132 (all since Jul 2026) | 67%, 23 with no client | ~1,100 | |

Agentic/AI content is real in both (upper bound 44% / 55% of speaking calls; the term list
over-counts "share my screen"). Prateek's calls are often product demos: they teach what the
product does more than how to handle a client situation.

## How the pipeline works today, and what assumes "Naren"

The live Brain (Bridge/v3) was built by `ops/rebuild_bridge.py`, which chains:

1. **Corpus** — `recordings/` + `recordings_pull_keep/`, fetched by
   `ops/fetch_avoma_recordings.py`, cleaned by the hygiene filters in
   `calibration/audit_naren_pull.py` (interviews, internal-only, staff-as-client, no client).
2. **Who is the expert** — ONE name, `NAREN_SPEAKER_NAME` in `Brain/.env`, read by
   `config.load_config()`; `preprocessing/transcript_parser._classify` marks that speaker
   `SpeakerRole.NAREN` and everyone else from Joveo as a colleague whose replies are skipped.
3. **Layer A (topics)** — `calibration/union_pool_fetch.py` → `calibration/adjudication_ab.py`
   (via `ops/run_union_adjudication.py`) → `calibration/union_taxonomy_gates.py`; artifact
   `adjudication_ab_union_base36.json`.
4. **Layer B (exchanges)** — `ops/ship_layer_b.py`: extract pairs (`v1/layer_b.extract_pairs`),
   route each to a topic, write `calls` / `kb_pairs`, vectors.
5. **Layer C (playbooks)** — `calibration/playbook_backfill.py` + `ops/load_playbooks.py`.
6. **Into production** — Neon → RDS by `ops/copy_brain_to_rds.py`; production via
   `POST /admin/setup/brain` (empty database only).

Hard-coded to Naren or his folders: `recordings` / `recordings_pull_keep` in
`union_pool_fetch.py`, `run_union_adjudication.py`, `union_taxonomy_gates.py`,
`playbook_backfill.py`, `ship_layer_b.py`; "Naren" ~130 times across
`ask_naren/composing.py`, `intake.py`, `rendering.py`. The tables have no column saying who
replied.

**The prompts that build a Brain do NOT name Naren** (checked 2026-12-02): topic judging uses
`PROMPT_LAYER_A_V2_TRIAGE` (no name; hides a group only if it is conversational machinery or
has no client need to respond to), and the playbook prompts say "the expert" and forbid naming
anyone. The "Naren Shankar leads Customer Success" text is in the unused `PROMPT_LAYER_A_V1`.
So no prompt changes for a new expert.

## The changes

### 0. Where the work happens

A new worktree and branch from `origin/work/ask-naren` (it holds the RDS/pgvector code
production runs; the main checkout is behind it and holds another session's uncommitted
work). Branch `feat/expert-brains`, PR into `work/ask-naren`.

### 1. An expert registry

`Brain/experts.yaml`: one entry per expert — key (`naren`, `prateek`, `paul`), display name,
Avoma email, transcript speaker name, corpus folders. Every script below takes `--expert` and
reads it from here. For `naren` everything resolves to today's values, so his runs are
unchanged.

The parser keeps its single-expert logic: a run for Prateek sets `NAREN_SPEAKER_NAME` to
Prateek's speaker name for that process only. (Renaming `SpeakerRole.NAREN` everywhere is a
large diff for no behaviour change; not done.)

### 2. Fetch and clean their calls

- `fetch_avoma_recordings.py --expert prateek` → `recordings_experts/prateek/`, plus the
  `.speakers.json` rosters the parser needs.
- **Add `recordings_experts/` to `.gitignore` first** — it is NOT ignored today, and these
  are client conversations in a public repo.
- Run the same hygiene filters as Naren's pull (`audit_naren_pull.py`, generalised to
  `--expert`), keeping the survivors.

### 3. Layer A for each expert — their own topic map

Run the existing chain with `--expert prateek` on his corpus only. Topic keys are prefixed
(`prateek:…`) so they can never collide with Naren's. Prompts unchanged (above). Product and
agentic questions count as answerable (decided 2026-12-02); the live prompt already treats any
client need as a topic, and Paul's small run checks that before Prateek's.

No threshold changes: `tuning.yaml` is used as-is. Its values were calibrated on Naren's
corpus, so the existing gates (`union_taxonomy_gates.py`) are re-run on each expert's map, and
a map that fails them is not shipped.

### 4. Layer B for each expert — their exchanges

Extract pairs from their corpus with production `extract_pairs`; route each ONLY among that
expert's topics (never into Naren's). Where a client line already produced a Naren pair in the
same call (both were on the call), the expert's pair is skipped and counted, because
`kb_pairs` is unique on (call, turn).

### 5. Layer C — their playbooks

`playbook_backfill.py --expert prateek` for his coachable topics, artifact tag
`pbf_prateek_*`, then the loader.

### 6. Schema — one additive column

Migration `0004`: `expert TEXT NOT NULL DEFAULT 'naren'` on `brain.scenarios` and
`brain.kb_pairs` (and in `Brain/db/schema.sql`). A constant default adds the column without
rewriting the table; every existing row reads `naren`.

### 7. The additive loader — `ops/add_expert_to_brain.py`

The one new tool that writes. `plan` (default, writes nothing) / `apply` / `remove`:

- One transaction. Inserts the expert's topics, calls (reusing an existing call row when the
  file is already there), exchanges, trigger vectors (from the local cache — never Pinecone),
  and playbooks.
- Refuses if any of the expert's topic keys or exchanges already exist.
- Fingerprints Naren's rows (counts + a checksum of ids and texts) before and after, and rolls
  back if anything differs.
- `remove <expert>` deletes only that expert's rows.

Targets the **staging** RDS Brain first.

### 8. Ask Naren — answer from all experts, say whose

- The pool loads every expert's coachable exchanges; search runs across all of them (one
  search, no "which brain" step).
- Each exchange carries its expert; the citation names it ("Prateek · <call>").
- The writer is told whose exchange it is, so it never presents Prateek's words as Naren's.
- Topic lists (rendered answers) show the expert.
- `GET /verify` reports counts per expert.
- The frontend type for the citation gains `expert` (`frontend/src/types.ts`, which must mirror
  the service contract exactly).

### 9. Measure on staging before production

- **Naren must not get worse:** golden set (release bar 16; today 18/22). Answers can shift,
  because his questions now also search Prateek's exchanges.
- **Prateek actually helps:** a small question set drawn from the topics his map covers (not
  from intuition — `ask-naren/docs/findings/corpus-is-onboarding-not-escalation.md`), blind
  read.

### 10. Into production

Production's RDS is reachable only from inside the deployment, and today's setup route only
fills an empty Brain. Add `POST /admin/setup/expert/{key}`: copies one expert's rows from
staging into production with the same refusals and Naren fingerprint as step 7. Snapshot first;
restart the service after (it loads its pool at startup). Ships through `coder-pets-tray`
(fix/<name> branch, operator merges).

### 11. Afterwards: keeping it fresh

The same job without step 3: fetch an expert's new calls, extract, route into their EXISTING
topics, add. First run: Naren's ~75 calls since August that the Brain has never seen. Re-learning
an expert's topics is a separate, deliberate run (monthly or every two months), not part of
this job.

### 12. Compare each new map with Naren's — a separate, last step

Not folded into the topic-judging call (decided 2026-12-02: one job per call). Free first:
cosine between each new topic's vector and Naren's 49. Then one LLM call over only the close
pairs, marking a new topic "overlaps Naren's X". The numbers decide: few overlaps, keep both
(answers name the expert); many, hide the overlapping new topics from search, so Naren stays
the voice on programmatic. Hiding is a per-topic setting, reversible without a rebuild.

## Order, and what is safe when

| Step | Writes to | Safe to run before review? |
|---|---|---|
| 0–2 | local files only | yes |
| 3–5 | local artifacts; spends gateway calls | yes, but see "gateway budget" |
| 6–7 | staging RDS | yes (staging) |
| 8 | code | yes |
| 9 | nothing | yes |
| 10 | production | **only after step 9 passes and you approve** |

## Risks and open decisions

- **Gateway budget.** Embedding Prateek's corpus is the big cost (his client turns for
  clustering plus ~20k exchange texts). The gateway allows 8 requests in flight per key,
  shared with production Ask Naren. Run embeddings with few workers, off-hours, or on a second
  key, or CSMs get "busy" answers.
- **How answers present a second expert** (decision for you and Vignesh): the plan names the
  expert on the citation and keeps the product name. Whether "Ask Naren" stays the name is not
  blocked by any step.
- **Paul is thin** (~65 client calls). His map may yield only a few coachable topics, and the
  gates may refuse it. Prateek goes first; Paul uses the same job.
- **Demo-heavy material.** Prateek's exchanges are product Q&A more than client-handling;
  step 9's question set should reflect that.

## Deferred: exchanges lost to noise topics (run AFTER the build, its tests and golden sets)

**The problem.** When a client line opens with "Yeah…/Okay…", Layer B files the whole exchange to
an acknowledgment sink even when the expert's answer is substantive. Paul: 168 of ~400 sink-filed
exchanges have a 60+ word reply. Naren's Brain has the same behaviour (47.5% sink).

**Already closed — do not re-run** (`Brain/docs/findings/layer-b-sink-rescue.md`): response-vector
rescue (over-rescues goodbyes), or-rule, blended trigger+response vectors (rescues 40% but breaks
42% of correct filings), content density, trigger–response coupling, length, call-edge position and
their combinations — eight signal shapes, each rejected on read samples.

**Untried arms, to run in parallel, offline, artifacts only:**

| Arm | Idea | Touches |
|---|---|---|
| control | today's `assign_scenarios` | — |
| A. trim the filler head | route on the client line with its leading acknowledgment sentences removed (stored text unchanged) | exchanges whose client line opens with filler |
| B. LLM placement, sink-filed only | one call per batch: client line + expert reply + the expert's topic list → which topic, or none | sink-filed only, so no collateral on correct filings |
| C. `sink_margin_delta` sweep | the one endorsed knob (+5.1pt recall / −2.6pt precision measured), "only with a judged sweep" — this is one | all exchanges |
| A+B | both | |

**How the winner is decided:**

1. **One answer key, labelled before any arm runs and blind to the arms.** Fixed random sample:
   all of Paul's sink-filed exchanges, 300 of Naren's, 300 of Prateek's, plus 200 already-filed
   ones (to catch collateral). Per exchange: is it substantive (a client need and an answer that
   teaches something)? If so, which topic fits best? Judge = a different model from arm B's, so
   B is not graded by itself. The operator reads ~40 labels; under 80% agreement, the key is not
   trusted.
2. **Score each arm on that key:** recovered (substantive sink-filed exchanges it puts under the
   RIGHT topic), wrongly rescued (junk it puts under a topic), broken (correct filings it moves).
3. **Pre-registered rule:** ≥80% of rescues correct, ≤2% of correct filings broken, recovers ≥30%
   of the lost substantive answers. Best recovery among passing arms wins; if none pass, today's
   behaviour stays.
4. **Before anything ships:** Naren's golden set must not drop (18/22 today), and the expert
   question sets (step 9) must not drop.
5. **Applying it to Naren re-files his existing exchanges** — a change to the live Brain, not an
   addition. Decide separately and deliberately; apply to the new experts first.

## Also queued (not in the build)

- **Naren's ~75–80 calls since August 2026** (never added): the first run of the "add calls" job
  (step 11).
- **Back up `Brain/gemini_embed_cache.db`** — the only copy of every vector paid for.
- **Commit the bridging code** that built the live Brain (now on this branch; it was only ever
  uncommitted work in the main checkout).
