# Brain MCP

A local MCP server that lets Claude read the Brain (what Naren, Prateek and Paul said on
recorded client calls) to build training courses, usually in Honen through Honen's own MCP.

```
Brain MCP (this, on your laptop) --> Claude --> Honen MCP (honen.com)
read-only, client names hidden        plans and writes the course
```

Nothing is public, nothing can write, and nothing is deployed. Claude Code starts the server
itself over stdio when it needs it.

## Tools

| Tool | What it gives |
|---|---|
| `list_situations` | Every teachable situation, most common first (by calls), with a `thin` flag |
| `get_situation` | One situation: summary, skills, and its playbook (arc, key moves with quotes, phrases, pitfalls) |
| `get_exchanges` | Real client/expert exchanges for a situation, most typical first |
| `search_exchanges` | Find exchanges by meaning (personal gateway key) or by exact words |
| `get_call_context` | The conversation around one exchange, from the full transcript |
| `suggest_courses` | OPTIONAL catalogue from `Brain/buckets.yaml` (local-only, see below); offered only when someone is unsure |
| `run_readonly_sql` | One SELECT, for exploring only |
| `search_docs` | Joveo's published product docs (Cortex) by meaning, filtered by product and page kind; each hit has its page url to cite, and release-notes hits say `release_notes: true` with the page's date |
| `list_doc_products` | Every product in the docs, with its chunk count in all and by page kind |

Every tool except `run_readonly_sql` works only on coachable situations with a live playbook
(120 as of 2026-12-04) and refuses anything else: sink topics and old playbooks never reach a
course. `run_readonly_sql` can see the whole `brain` schema, which is why it is for exploring
only.

The docs tools read the local SQLite store that `ops/chunk_cortex.py` builds
(`Brain/cortex_kb/chunks.db`, git-ignored; `CORTEX_CHUNKS_DB` points elsewhere). They need no
database login, only the personal gateway key (one embedding per search, in the same space as
the exchanges). Docs are Joveo's own published pages, so they are **not** name-masked. Without
the store, the two tools say how to build it and every other tool works as before.

Read-only, three ways: the login (`ask_naren_service`), a refusal of any login that could
write (checked on every connection), and read-only sessions. The SQL tool takes one SELECT
and runs it on a throwaway connection, so nothing it sets can outlive the call.

## Setup (once)

1. `Brain/.env` needs `BRAIN_MCP_DATABASE_URL`: the read-only `ask_naren_service` URL of the
   **staging** RDS Brain (production's RDS is reachable only from inside its cluster).
2. `Brain/.env.personal` needs your **personal** `LLM_GATEWAY_KEY` for meaning search. The
   server refuses the shared key: a second process on it breaks production's per-key budget
   (ADR 0010). Without it, use `search_mode="words"`.
3. Transcripts (`recordings*/`, `csm_recordings/`) on disk, for `get_call_context` and masking.
   For the docs tools, the docs store: `python ops/sync_cortex.py` then `python ops/chunk_cortex.py`.
4. Register it with Claude Code (local scope, so the path stays out of the shared settings):

   ```bash
   claude mcp add --scope local brain -- /path/to/CS-platform/.venv/bin/python /path/to/CS-platform/Brain/brain_mcp/server.py
   ```

5. Connect Honen: `claude mcp add --transport http --scope local honen https://honen.com/api/mcp/mcp`,
   then `/mcp` in Claude Code to sign in.

## Suggested courses (`Brain/buckets.yaml`) are local-only

The 13 suggested courses name Prateek's and Paul's situations, some of which describe partner
deals, so the file is git-ignored and never goes to this public repo. Copy it from a teammate
who has it; without it, `suggest_courses` says so and Claude groups situations itself.

## Names

Hidden by default: emails (`[email]`), client domains and companies (`[client]`), call
filenames (`[call 2024-06-25]`), and **every person's name except the three experts**, Joveo
colleagues included (`[name]`). `masking.py` judges each word, using:

- every attendee list, every transcript speaker line, every call filename, and the playbooks'
  evidence domains;
- **the net:** a capitalised word that the transcripts write mid-sentence but (almost) never in
  lowercase is a name, which catches people and companies no list holds, misspellings and
  cities.

Kept visible: Naren, Prateek, Paul; Joveo and MOJO; job boards, ATS vendors and tools (Indeed,
Workday, SAP, Jira...); languages, countries, months; recruiting jargon; the situation names'
own words. SQL error messages are masked too.

**Measured 2026-12-04** on all 22,312 texts of the 120 live situations, against the 442 terms
the first course builds removed by hand (6,061 occurrences):

| | before | after |
|---|---|---|
| leak terms still visible | 96.5% | 19.9% (about 850 of these are kept on purpose: MOJO, "Pratik", industry names, months, regions) |
| ordinary words hidden in name-free playbook text | 77 | 0 (the 4 changes are real client names) |
| time to mask everything | 122 s | 16 s |

What still gets through: names that are also ordinary words (Will, Happy, Wells), unknown
ALL-CAPS acronyms, and the odd misspelling of an ordinary word. **Reread before publishing.**
`show_client_names=true` is for your own understanding, never for Honen.

The first build reads every transcript once (about 30 s) and caches what it learns in
`Brain/.brain_mcp_cache.json`, git-ignored because it holds names.

## Tests

```bash
cd Brain && ../.venv/bin/python -m pytest tests/test_brain_mcp_masking.py tests/test_brain_mcp_docs.py tests/test_buckets.py -q
```
