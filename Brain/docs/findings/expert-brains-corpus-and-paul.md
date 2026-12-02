# Expert Brains — corpus measurements, Naren's coverage gap, Paul's and Prateek's maps (2026-12-01/02)

[Findings index](INDEX.md) · Plan: `docs/superpowers/plans/2026-12-02-expert-brains-prateek-paul.md`
(repo root)

Why this work exists: KJ's feedback on Ask Naren (stand-up, 1 Dec) — it knows little about
agentic/AI products; map Prateek's and Paul's calls the same way as Naren's and bundle them in.
Decided with Vignesh the same day: for the next four weeks the goal is L&D (Ask Naren + Prateek/Paul
+ Honen courses), and Pratik/Paul mapping is first.

All numbers below are read-only measurements against Avoma (no corpus file, database or index was
written to measure them). Scripts were scratchpad one-offs; the shipped tools are listed at the end.

## 1. How much material Prateek and Paul have

Avoma, 2025-01-01 → 2026-12-01, meetings with a ready transcript:

| | meetings w/ transcript | expert speaks | est. exchanges | notes |
|---|---|---|---|---|
| Prateek (`prateek@joveo.com`, "Prateek Mishra") | 1,115 | 812 (73%) | 10,851 | peak Nov 2025–May 2026 (80–135/mo), 8–14/mo since Aug 2026 |
| Paul (`paul@joveo.com`, "Paul Bacon") | 132 | 88 (67%) | ~1,100 (sample) | all since Jul 2026, ~25/mo; 23 speaking calls have no client |
| Naren (reference) | 1,662 | about half | — | steady 40–100/mo |

- Full Prateek run (all 1,115, not a sample): median share of words 28%, median 11 client-line →
  his-answer exchanges per speaking call. The 120-call random sample had predicted 75% / ~10,000 —
  the sample was accurate.
- Agentic content is real: 47% of Prateek's speaking calls and 55% of Paul's have 3+ agentic/AI
  terms in the expert's own speech. **That is an upper bound**: the term list matches "screen"
  in "share my screen".
- Prateek's calls are often **product demos** ("Conversational AI Demo" with Monster, Adecco,
  iCIMS). They teach what the product does more than how to handle a client situation.

## 2. "Naren has 1,662 calls but the Brain has 393" — explained, no data was lost

The `recordings/` folder (393 transcripts, Jul 2025–Jun 2026) is only the first batch. The live
Brain is built from it **plus** `recordings_pull_keep/` (690 calls, 2023–Jul 2025) — the survivors
of a 4-year pull of 1,197 calls (`ops/fetch_naren_4yr.py`; 412 overlapped, 785 new, 690 kept after
`calibration/audit_naren_pull.py`: 78 internal, 12 interviews, 5 with no client). About 1,060 calls.

Checked call by call for March 2026 (Avoma 95, Brain 45): **47 of the missing 50 are meetings
where Naren never speaks** (the fetchers skip these on purpose — they yield no Naren answer); 3
were fetched and filtered (internal/interview); 0 were actually missing.

**The real gap is recency.** The corpus has 33 calls from May 2026, then 1 in June and 1 in August,
and none since; it has not been refreshed since the August pull, and the 2026-10-10 rebuild reused
the same calls. Jun 2026 → Nov 2026, Naren speaks in:

| | with transcript | Naren speaks | never speaks | fetch timed out |
|---|---|---|---|---|
| Jun–Jul | 119 | **0** | 115 | 3 |
| Aug–Sep | 88 | 27 | 55 | 5 |
| Oct–Nov | 131 | 47 | 77 | 7 |

So **~75–80 new Naren calls** (Aug–Nov) have never been in the Brain. June–July is real, not a
labelling bug: 12 sampled calls have no speaker named Naren at all, while October's carry
"Naren Shankar" correctly. ~7% of the corpus — the first run for the "add calls" job, not a source
of much agentic coverage.

## 3. Cleaning (same filters as Naren's pull, unchanged)

| | fetched (expert speaks) | KEEP | internal | interview | expert not parsed |
|---|---|---|---|---|---|
| Paul | 88 | **63** | 25 | 0 | 0 |
| Prateek | 825 | **649** | 168 | 8 | 0 |

- `expert_not_parsed` (new, experts only): a kept call with no turn parsed as the expert = a
  speaker-name mismatch. Zero for both — the registry names match Avoma.
- **Prateek's interview filter catches product demos.** Of 8 flagged, 5 are client calls about the
  AI-interviewer product (Cornerstone, SmartRecruiters ×2, Avionte, IMKO), 2 are real hiring
  interviews, 1 internal training. **Decision (2026-12-02): not fixed** — the filter stays exactly
  Naren's.
- **Prateek's "internal" holds 21 probable client/partner calls** whose clients have no email on
  the roster (SEEK, Cornerstone EMEA/LATAM, Asymbl, Impact Employment, Integrity Staffing…); 86 are
  hiring interviews he runs and 60 have no client lines. **Decision: left out** — a client without
  an email cannot be told from a colleague without one, and colleagues read as clients is how
  interviews once became Naren's largest "topic".

### 3a. Hiring interviews Prateek RUNS slipped through — found after his first map, removed

Prateek runs Joveo's engineering hiring rounds. When a candidate joins with a gmail/hotmail
address, Naren's funnel reads the call as a client call: **99 of his 649 kept calls were hiring
rounds** (SDE coding/DSA, intern, product-designer rounds; "R1–R4 … | Joveo" titles), contributing
**918 of 7,292 exchanges (12.6%)** and whole topics — `technical_assessment_solution_approach_
validation` (195 exchanges) was built almost entirely from coding interviews. The same failure
once made interviews Naren's largest "topic" (`corpus-and-measurement-notes.md`).

**Decision (2026-12-02, made autonomously overnight, operator asleep, to be reviewed):** remove
them, for new experts only. This is NOT the interview-filter loosening the operator declined (that
would have KEPT AI-interviewer demos); it tightens the filter to its stated purpose.
`audit_naren_pull.is_hiring_round` keys on Joveo's invite title format (`- R<n> … | Joveo`,
`| R<n>`, `<role> - <candidate> - …`, `Reference Check`). Checked against every subject in both
pulls: it catches all 99 kept rounds and no client call — every other kept subject mentioning
interviews or candidates is a client call ABOUT the AI-interviewer product (iCIMS, Greenhouse,
Tenet, Korn Ferry, Avature…), which stays. Paul: 0 matches. `--promote` now moves curated hiring
rounds to `recordings_experts/<expert>_excluded_hiring/` (never deletes), keyed on each call's own
subject. Prateek's corpus: **649 → 550 calls**. The contaminated first build is kept as
`artifacts/*prateek*_v1hiring.json` for comparison or rollback.

**How Prateek's final map was made — the v1 map, cleaned, not a rebuild.** A full rebuild
(re-cluster 36,242 turns → 287 clusters, re-adjudicate) was started and STOPPED at 25/287: the
gateway was ~1.5 min per adjudication call in daytime (~10 s overnight), ~4 h. Measured first
instead: in the v1 map the hiring rounds formed their OWN topics — of 56 coachable topics, 36 hold
0% hiring exchanges, 12 hold 1–10%, 2 hold a single one, and 6 are ≥50% hiring. So the v1 map is
used with **the 5 topics ≥60% built from hiring rounds retired** (demoted to noise:
`technical_assessment_solution_approach_validation` 81%, `..._conditional_logic_and_control_flow`
79%, `technical_indexing_and_parameter_specification` 70%, `..._function_implementation_guidance`
64%, `..._programming_language_support` 63%); `browser_extension_and_permission_troubleshooting`
(4/7, 57%) stays — one source is a SmartRecruiters client call about the scheduling extension.
`ops/expert_layer_b.py --taxonomy-arm prateek_base36_v1hiring --retire ...` records both in its
output. Residual: the v1 clusters were fitted with interview turns present; 36/56 topics show no
trace, which is the measured bound. The stopped rebuild's checkpoint
(`adjudication_ab_prateek_base36_ckpt.json`, `prateek_clusters.json`) resumes at zero re-spend if a
clean refit is ever wanted.

**Prateek, final (Layer B):** 550 calls → **6,374 exchanges, 3,547 under 51 coachable topics,
sink share 44.4%** (Naren 47.5%). Verified 0 exchanges from hiring rounds. 9 of 51 topics hold
<10 exchanges. Largest: partner/reseller pricing design 356, general pricing model 297, ATS/CRM
integration 283, partner-brokered resell 209, AI voice and video interview evaluation 197,
full-funnel TA platform value chain 160, candidate messaging channels 157, landing page and
conversion tracking 142. 1,462 of 2,827 noise-filed exchanges have a 60+ word reply (the deferred
noise-topic fix).

## 4. Paul's map (Layer A) and exchanges (Layer B)

Built by `ops/expert_layer_a.py` with exactly the live map's recipe (UMAP seed 42, HDBSCAN min 16,
merge 0.97, centroid rescue, adjudication on `gemini-3.6-flash` @ medium, membership `base`):

- 3,598 client turns / 63 calls → **59 clusters** (noise 32.9% → 20.6% after rescue), adjudicated
  0 failures, one served model.
- **20 coachable topics**, 34 sinks (all genuinely acknowledgments/filler/greetings/small talk),
  3 logistics, 5 merged. Product/agentic questions counted as coachable **with the prompt
  unchanged** — e.g. *addressing AI interview skepticism and fraud concerns*, *evaluating AI
  screening and automated engagement modules*, *tailoring screening for frontline and resumeless
  hiring*, *configuring knockout questions*, *SMS notification triggers*; plus partner/commercial
  topics (pricing and bundling, outcome-based billing, partner commercial models).
- Layer B (`ops/expert_layer_b.py`, bridging ON): **804 exchanges, 403 under a coachable topic,
  sink share 49.9%** (Naren: 47.5%). All 20 topics hold exchanges; 4 hold fewer than 10.
- Weak spots seen by reading: some exchanges are mid-thought fragments; and **168 of the ~400
  sink-filed exchanges have a 60+ word reply** — a client line opening "Yeah…" files the exchange
  to an acknowledgment sink even when the answer is substantive. Same behaviour as Naren's Brain
  (findings `layer-b-sink-rescue.md`, eight signal shapes closed). The untried fixes are written up
  in the plan, §"Deferred: exchanges lost to noise topics", to run **after** the build, its tests
  and golden sets exist.

## 4b. Playbooks (Layer C), Naren's rules unchanged (2026-12-02)

`ops/expert_layer_c.py` runs `calibration/playbook_backfill.py` (gemini-3.6-flash @ medium, 3
quotes per move, verbatim snap, PB0/PB1) with only its three Naren-wired inputs swapped
(exchanges, accounts, topic descriptions) and database connections forbidden. Every coachable
topic attempted, as decided.

| | Paul | Prateek | Naren live |
|---|---|---|---|
| playbooks / coachable topics | 20 / 20 | 51 / 51 | — |
| collapsed below 3 moves | 0 | 0 | — |
| moves | 68 | 187 | — |
| PB1 per-move (diagnostic only) | 21% | 37% | — |
| **single-account moves** | **53%** | **30%** | **8.6%** (`brain-rebuild-36flash.md`) |
| topics with <5 selected exchanges | 5 | 4 | — |
| chat calls | 44 | 134 | — |

Read: every topic produced a playbook, but a large share of the advice rests on one client's
calls — the "one client's quirk" risk the single-account measure exists for. It follows from
corpus size (Paul 63 calls). Not acted on: the operator chose unchanged thresholds; the decision
(load as is, or drop/mark mostly-single-account playbooks) is open before the loader runs.

Operational: the operator's personal gateway key allows 100 requests per window — 5 parallel
embedding top-ups exceeded it (3 shards failed, re-run sequentially). Run embedding top-ups one
process at a time on that key.

## 4c. Staging A/B: the same code with and without the experts (2026-12-02 evening)

Local Ask Naren (worktree, COMPOSE on, personal gateway key) against the staging RDS Brain.
Arm "with": Naren + Paul + Prateek (11,124 answerable exchanges, 120 topics, 120 live
playbooks; /verify all green). Arm "without": both experts removed with
`ops/add_expert_to_brain.py remove` (7,182 exchanges, 49 topics), then re-applied; Naren's
fingerprint identical on every remove/apply. Same code in both arms, so a Naren-only prompt is
byte-identical and only the retrievable material differs. Runs and grades:
`ask-naren/golden/recordings/runs/experts-*` and `.../experts-ab/` (git-ignored: client names).
Blind reader on Sonnet; speaker names masked to "the expert" in every answer.

**Naren's golden set (11 cases, 2 runs per arm).** Calibration PASS (2 disagreements, both
stricter than Naren, the same two as every earlier read).

| | with run 1 | with run 2 | without run 1 | without run 2 | prod baseline (4 Nov) |
|---|---|---|---|---|---|
| score /22 | **21** | **20** | 16 | 17 | 10 |

22/22 answered in both arms, slowest 27.0s. With experts, 01 (tracking) and 02 (ATS) were
grounded in Prateek's exchanges in some runs and still passed. Read it carefully: 05 (pricing
follow-up) passed in both "with" runs and failed in both "without", but all four rest on the
same Naren calls -- the difference is whether the stale "% of media spend" fee came back, which
earlier runs show is run-to-run variance, not the experts. Without 05 the gap is 19/18 vs 16/17.
Conclusion: **no regression on Naren's set (release bar 16 met in every run); a possible small
gain that two runs cannot establish.**

**Expert question set (14 questions, `ask-naren/golden/experts-2026-12-02.json`, 1 run per
arm, pairwise).** CAVEAT: written by Claude from the expert topic list (the best-supported
topics, mostly agentic), not by a CSM -- so it measures coverage and attribution, not accuracy
on real demand (memory: eval cases must not restate the prompt).

| | with experts | without |
|---|---|---|
| judged better | **11** | 1 (X04 "prove it's real AI": the expert answer drifted to messaging campaigns) |
| tie | 2 | 2 |
| usable good / thin / wrong | **12 / 2 / 0** | 3 / 10 / 1 |
| on topic | **14/14** | 11/14 |
| declined | 0 | 1 |

With experts, 12 of 14 rested on Prateek's exchanges, 2 on Naren's, none on Paul's (his 403
coachable exchanges are few; the frontline/knockout questions aimed at him matched Naren's
calls). **Attribution:** all 15 expert-grounded answers (golden + expert set) name the expert
in the text; none presents an expert's words as Naren's; one mixed answer says "As Prateek
and Naren explain". **Watch:** X03 (which LLM) answered from Prateek but added "not trained on
your data" and ISO claims its source line does not support -- the writer adding facts, the
known failure mode (`ask-naren/docs/findings/answer-failure-modes.md`); X13 likewise in both
arms.

## 5. Things found that matter beyond this work

- **The code that built the live Brain was never committed.** Production's bridge-v3 Brain was
  extracted with backchannel bridging (`BRAIN_BRIDGE_BACKCHANNELS`, `v1/layer_b.py`), which existed
  only as uncommitted changes in the main checkout. It is now on `feat/expert-brains`, and expert
  extraction turns it on so the experts match Naren's live extraction.
  *What it is:* when cutting calls into exchanges, a client "Yeah."/"Okay." (≤3 words, no
  question mark) in the middle of the expert's reply no longer ends the reply, so what follows —
  often the reason behind the advice — stays in the exchange.
  *Is it production?* As DATA, yes: `ask-naren/golden/README.md` (2026-11-10/11) records the
  bridged Brain "B" beating the old one 20–8 on held-out questions, then shipping on 11 Nov; the
  committed `ask_naren/retrieval.py` cites "2026-11-11: the bridged Layer B"; the RDS cutover
  copied that Brain (`bridge-v3`). As CODE, it never needs deploying: the service does not
  extract exchanges, the offline pipeline does. **Decision (2026-12-02): keep it ON for every new
  expert, and commit it with this branch** so the live Brain is reproducible. (That golden
  README section is itself uncommitted in the main checkout.)
- **The live map's prompts never name Naren.** Topic judging is `PROMPT_LAYER_A_V2_TRIAGE`; the
  playbook prompts say "the expert" and forbid naming anyone. The "Naren Shankar leads Customer
  Success" text is in the unused `PROMPT_LAYER_A_V1`. No prompt changes for a new expert.
- **The gateway embeds at ~1.7–1.8 requests/s per key** (429s above that), not the 140–150/min
  previously assumed. Prateek's ~43,800 client lines are ~7 hours, and production Ask Naren
  shares that per-minute allowance.
- **`gemini_embed_cache.db` is the only copy** of every vector paid for (437 MB before Prateek,
  local, git-ignored). Back it up.

## Tools added on `feat/expert-brains` (worktree `../CS-platform-experts`)

| Tool | Does |
|---|---|
| `experts.yaml` + `shared/experts.py` | the registry: name, Avoma speaker name, email, corpus folders, topic-key prefix. Naren's entry = the pre-registry pipeline |
| `ops/fetch_naren_4yr.py --expert X` | X's calls + rosters + manifest into `recordings_experts/X_pull/`; refuses any curated folder; a call counts as fetched only with both files |
| `calibration/audit_naren_pull.py --expert X [--promote]` | Naren's hygiene funnel over X's pull (+ `expert_not_parsed`, experts only); `--promote` copies KEEP calls into `recordings_experts/X/`, never overwrites, refuses naren |
| `ops/expert_layer_a.py --expert X pool/embed/cluster/adjudicate` | the live map's recipe on X's corpus → `artifacts/X_clusters.json`, `adjudication_ab_X_base36.json`; refuses naren |
| `ops/expert_layer_b.py --expert X plan/run` | X's exchanges (bridging ON) routed only among X's prefixed topics → `artifacts/X_scenarios.json`, `X_layer_b.json`; no database; refuses naren |
| `ops/expert_layer_c.py --expert X [--synthesize] [--shard i/n] [--merge n] [--gateway-key personal]` | X's playbooks through the unchanged `playbook_backfill` with exchanges/accounts/topics from X's artifacts → `artifacts/pbf_X_*`; database connections forbidden; `--merge` checks inputs and topic coverage; refuses naren |

Transcripts live in the main checkout's `Brain/recordings_experts/` (git-ignored there via
`.git/info/exclude`, on the branch via `.gitignore`); the worktree links to it, to the artifacts and
to the embedding cache.
