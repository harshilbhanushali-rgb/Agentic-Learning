# Ask Naren may answer from product docs, labelled as docs

**Status:** decided 2026-12-15. **Built behind `PRODUCT_DOCS = False`** (`Brain/ops/serve_ask_naren.py`, branch `feat/cortex-docs`). **Not shipped:** measured below, and it does not yet clear the bar on Naren's own set.

Ask Naren's promise has been "an answer grounded in what an expert really said on a call, or a decline". The calls cover what clients happened to raise, and they age: newer products (Tandem, Career Agent, the chatbot's WhatsApp and SMS channels) barely appear, and packaging has changed since many of them were recorded. Naren's own testing asked for Cortex, Joveo's published product documentation, and 5 of the 12 cases in his golden set (03, 06, 07, 09, 12) need documentation his calls do not hold. We now have read-only access to Cortex (979 published pages, chunked and embedded in the same space as the call exchanges).

We decided that **when only the docs answer a question, Ask Naren answers from the docs, labelled as docs**, with the page link and no expert quote. An answer can rest on the calls, on the docs, on both, or on neither:

| The answer is in | Ask Naren |
| --- | --- |
| calls only | answers from the expert, as today; the docs are not forced in |
| docs only | answers from the docs, labelled "From the product docs: no expert call covers this", with the page link |
| both | docs for what the product does, the expert for how to handle the client; each cited |
| neither | declines, as today |

## How it holds together

- **A doc chunk is a third grounding source for the one grounding gate.** A docs answer's quote must verify verbatim against a doc chunk it was shown, exactly as a call answer's quote must against an exchange. The gate does not change; only the set of sources does. A docs answer is therefore still a grounded answer.
- **The writer is shown two labelled blocks** (expert calls; product docs) and told to use only what actually answers the question, which can be one block, both or neither. It judges each block separately because of the known failure (issue #9): a right-topic passage that answers a different question. Two blocks are two chances for it.
- **Docs win on product facts.** Where an old call and the docs disagree about what a product does, is called or includes, the answer follows the docs and says so.
- **Release notes stay labelled.** A chunk from a release-notes page carries "[Release notes]" and its date, because it describes a launch and is not updated afterwards.
- **One embedding searches both stores**, so adding the docs costs no extra embedding call per search.

## Considered options

- **Decline, but link the doc** ("No expert has covered this; here is the official page"). Safer, and it keeps Ask Naren purely about experts, but on exactly the new-product questions the calls miss it gives the CSM a link instead of an answer. Rejected for that reason.
- **Docs only as background to the expert's answer, never answered alone.** Same outcome as declining on every docs-only question.

## Consequences

- **The response contract changes.** An answer needs to say what it rests on (expert call, docs page, or both), and the page must show the docs label and link. The `AskNaren*` types in `frontend/src/types.ts` mirror the service contract exactly, so both move together.
- **Production needs the chunks where it reads.** Production reads Postgres (RDS with pgvector); the chunks live today in a local SQLite file built by `Brain/ops/chunk_cortex.py`. A daily sync-and-chunk job on EC2 is planned to keep them current; only new or changed chunks cost a model call. The service reads `brain.cortex_chunks` once at startup when the Brain database has it, and searches in memory as it does the SQLite file (2026-12-18). So a day's new chunks reach answers at the next restart.
- **The CSM can turn docs off per question** (2026-12-18). A "Product docs" chip after the people chips is shown only when `GET /experts` reports `docs: true`. It is on by default and remembered per browser. Off sends `docs: false`, and that question is answered exactly as on a service without docs. Design: https://claude.ai/artifact/Rj4WE7czKwfqYLekwswzRq.
- **Measure before shipping:** docs off vs on over the golden set, with cases 03, 06, 07, 09 and 12 as the ones that should move, and the rest as guards that must not get worse.
- **"Ask Naren" now answers beyond Naren's calls.** The name stays; the label is what keeps a docs answer from being read as Naren's advice.

## Measured so far (2026-12-15/16, staging Brain, 3 runs per arm, blind Sonnet readers)

| | docs on | docs off |
|---|---|---|
| 14 product questions (Prateek/Paul set), pairwise over 3 runs | **23 better** | 9 better (10 ties) |
| Naren's golden set (calibrated reader), per run | 18, 18, 19 / 22 | 19, 20, 20 / 22 |

- **Docs win clearly on product questions**: they add facts the calls lack (one-way SMS in the
  UAE/KSA, WhatsApp template rules, interview integrity checks, calendar sync, no mid-interview
  language switch).
- **On Naren's onboarding set docs are 1-2 points lower in every run** (guard case 02 leaned on
  configuration detail; case 05 failed once). The cases expected to gain (03, 06, 07, 09, 12) did
  not move: today's calls-only path already passes 06, 07 and 12.
- **Attribution:** run 1 had one answer crediting documentation to the expert; the writer rule now
  attributes each point (commit 6856136). The blind reader's misattribution flag proved unreliable
  (it also flagged docs-off answers), so this is still to be checked by hand (product question X11).
- **Docs answered nothing the calls could not:** 0 docs-only answers in run 1, 1 in runs 2-3; the
  writer used docs in almost every answer once they were shown.
- **Speed:** median 17s vs 16s; nothing past the 45s service deadline.

**Bar to ship:** level on Naren's set, ahead on product questions, no misattribution. Only the
second is met. Next: read the slips (02, 05, X11), then try gating docs (only when Prateek/Paul are
consulted, or only when the calls do not answer), and re-run.
