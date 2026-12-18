# Ask Naren on Postgres + pgvector (AWS RDS)

Since 2026-11-23, Ask Naren can run from one Postgres database on RDS in place of Neon
(Brain's tables) plus Pinecone (the vectors). This folder holds what that database needs.
It is synced into the deployment with the rest of `ask_naren/`, so the same files run from a
laptop or inside the deployed image.

## What lives where in the database

The database is **shared with another application**, which owns `public`. Nothing of ours
goes there.

| Schema | Holds | Created by |
|---|---|---|
| `extensions` | pgvector | `migrations/0001` |
| `brain` | Brain's tables (from `Brain/db/schema.sql`), `trigger_vectors`, `cortex_chunks`, `schema_migrations` | `0001`, `0002`, `0004`, `ops/copy_brain_to_rds.py`, and `ops/load_cortex_pgvector.py` |
| `ask_naren` | users, sessions, threads, turns, feedback | `frontend/db/migrations` |

| Login | Used by | Can |
|---|---|---|
| master (`postgres`) | migrations and copies only, from a laptop | everything; **never give it to the app** |
| `ask_naren_service` | the Python service (`DATABASE_URL`) | SELECT six `brain` tables; every session read-only |
| `ask_naren_app` | the web app (`ASK_NAREN_DATABASE_URL`) | the `ask_naren` grants in `frontend/db/provision/grants.sql` |
| `ask_naren_admin` | the users CLI, optional | users and sessions only |
| `ask_naren_cortex_loader` | `ops/load_cortex_pgvector.py` from `ops/cortex_daily.sh` (`ASK_NAREN_CORTEX_LOADER_URL`) | read and write `brain.cortex_chunks` (product docs, migration `0004`); nothing else |

All of them are SQL-created. RDS has no equivalent of Neon's Console roles to avoid, but the
master user is a member of `rds_superuser`, and the web app refuses to serve as one
(`frontend/src/server/privilege.ts`).

## Setting up a database

1. **Migrations and grants.** Put the master URL in `Brain/.env` as `ASK_NAREN_MIGRATE_URL`
   (never on a command line), then from `Brain/`:

   ```bash
   python -m ask_naren.db.migrate --also ask_naren=../frontend/db/migrations \
       --grants ../frontend/db/provision/roles.sql ../frontend/db/provision/grants.sql
   ```

   Or from the deployed image, with the variable in an env file:
   `docker run --rm --env-file .env <ask-naren image> python -m ask_naren.db.migrate`.
   Each file runs once; an edited, already-applied file stops the run. `--dry-run` lists
   what is pending and writes nothing.

2. **Passwords.** `ALTER ROLE <role> PASSWORD ...` for the three logins. RDS accepts a
   SCRAM-SHA-256 verifier, so the plaintext need never reach the server's logs. Keep the URLs
   in git-ignored env files only.

3. **Data.** From `Brain/`, on a laptop with the local embedding cache:

   ```bash
   python ops/copy_brain_to_rds.py brain --from DATABASE_URL_BRIDGE --label bridge-v3
   python ops/copy_brain_to_rds.py ask-naren --from DATABASE_URL_PRE_REBUILD
   ```

   Both take `--dry-run` and `--replace`. **Stop the app first and restart it after**: the
   copy refuses while the service (`brain`) or the web app (`ask-naren`) is connected, and a
   running service that finds its Brain replaced answers with an error until restarted,
   rather than quoting exchanges by ids that now mean something else. The vectors come from `Brain/gemini_embed_cache.db`,
   **never from Pinecone**: bulk vector reads there exhausted the account's monthly egress on
   2026-11-11 and took production search down. The copy writes
   `brain_meta.vector_store = pgvector`, which is what switches the service to this store.

4. **Check it.** Start the service with `DATABASE_URL` set to `ask_naren_service`'s URL and
   call `GET /verify`. It reports the login, read-only status, pgvector's version, table
   counts, vector width, that every answerable exchange has a vector, and that sampled
   vectors find themselves. HTTP 200 means every check passed; 503 names what failed.

## A database only the deployment can reach (production): POST /admin/setup

Production's RDS cannot be reached from a laptop, so the deployed service fills it itself
(`admin_setup.py` here). Nothing below changes what CSMs see: the service keeps answering from its
current `DATABASE_URL` the whole time.

1. **Turn it on.** The platform already sets `POSTGRES_URL` (the NEW database, master
   login) on the deployment; setup uses it as the admin login (`ASK_NAREN_MIGRATE_URL`, if
   set, overrides it). Add these, temporarily:

   | Setting | Value |
   |---|---|
   | `ASK_NAREN_SETUP_TOKEN` | a random string of 32+ characters (the password for the two routes) |
   | `ASK_NAREN_SETUP_BRAIN_FROM` | staging's `ask_naren_service` URL (read-only; the Brain is already there, vectors included) |
   | `ASK_NAREN_SETUP_LOGINS_FROM` | the web app's current `ASK_NAREN_DATABASE_URL` (Neon) |
   | `ASK_NAREN_SETUP_SERVICE_PASSWORD` | a new password for `ask_naren_service`, 16+ characters |
   | `ASK_NAREN_SETUP_APP_PASSWORD` | a new password for `ask_naren_app`, 16+ characters |

   At cutover the two logins' URLs are `POSTGRES_URL` with the login and password swapped:
   `postgresql://ask_naren_service:<service password>@<host:port/db of POSTGRES_URL>?sslmode=verify-full`
   for `DATABASE_URL`, and the same with `ask_naren_app` plus
   `&sslrootcert=/usr/src/app/db/certs/rds-global-bundle.pem` for the web app.
   **`POSTGRES_URL` itself must never be `DATABASE_URL`:** the service refuses to start as an
   RDS admin, and the web app refuses to serve as one.

2. **Fill the Brain, any time before cutover:**

   ```bash
   curl -X POST -H "Authorization: Bearer $TOKEN" https://<ask-naren>/admin/setup/brain
   curl -H "Authorization: Bearer $TOKEN" https://<ask-naren>/admin/setup   # until status != running
   ```

   Migrations, the two logins' passwords, the Brain and its vectors, then a login as each to
   prove what it can and cannot do. `done` with counts, or `refused`/`failed` with the reason.

3. **At cutover**, with the web app stopped (so nothing written mid-copy is lost):
   `POST /admin/setup/logins`, then point `DATABASE_URL` and `ASK_NAREN_DATABASE_URL` at the
   new database, start both, and check `GET /verify`.

4. **Turn it off:** remove every `ASK_NAREN_SETUP_*` setting (and `ASK_NAREN_MIGRATE_URL`
   if it was used). The routes then answer 404, exactly as if they did not exist.

**It only ever fills an EMPTY database, and checks that first.** A target holding a Brain,
or one Ask Naren is connected to, is refused before any migration or password change. A
login's password is never changed while that login is connected anywhere on the instance.
The sign-in copy refuses unless users, threads, turns and feedback are all readable and there
is at least one user. No setting's secret is logged or returned. Rehearsed end to end on
2026-11-24 against a throwaway database on staging, after a bug hunt: both steps `done`,
counts equal, a second run refused in 2s with nothing changed, `/verify` all green.

## Adding another expert to production: POST /admin/setup/experts (2026-12-02)

The same route and settings as above, for a production Brain that already exists. It copies
**every expert other than Naren** (their calls, topics, exchanges, trigger vectors, playbooks
and `brain_meta` rows) from the Brain source into production. Plan:
`docs/superpowers/plans/2026-12-02-expert-brains-prateek-paul.md` step 10.

1. **Put the experts on staging first**, from a laptop: `python ops/add_expert_to_brain.py
   plan|apply --expert <key>` (`Brain/ops/`), then test there.
2. **Turn the route on** with only `ASK_NAREN_SETUP_TOKEN` and `ASK_NAREN_SETUP_BRAIN_FROM`
   (staging's `ask_naren_service` URL). No password settings: this step changes no login.
3. **Run it**, then follow it as before:

   ```bash
   curl -X POST -H "Authorization: Bearer $TOKEN" https://<ask-naren>/admin/setup/experts
   curl -H "Authorization: Bearer $TOKEN" https://<ask-naren>/admin/setup   # until status != running
   ```

4. **Restart the service** (it loads its pool at startup), check `GET /verify`, then remove
   the setup settings.

It refuses, before writing anything, unless Naren's rows (counts and checksums of his calls,
topics, exchanges, vector ids and playbooks) are **identical** on both sides -- the experts'
rows keep their source ids and some sit on calls the two Brains share -- and unless none of
the experts and none of their ids is already in production. The `expert` column is added in
its own short transaction (an `ALTER TABLE` lock, which searches would otherwise wait on for
the whole copy); the rows are then copied in one transaction that is rolled back if any count
differs from the source or Naren's fingerprint moves. Unlike `brain`, it runs while Ask Naren
is serving: it only inserts rows the running service does not know about until it restarts.

## Product docs into production: POST /admin/setup/docs (2026-12-18)

The same route, for a production Brain that already exists. It applies migration `0004` and
Brain's `grants.sql`, then copies every row of `brain.cortex_chunks` from the Brain source into
production (ADR 0020). It needs no new settings: `ASK_NAREN_SETUP_TOKEN` and
`ASK_NAREN_SETUP_BRAIN_FROM` (staging's `ask_naren_service`), as for `experts`.

1. **Load staging first**, from a laptop: `python -m ask_naren.db.migrate` (0004 and grants),
   then `python ops/load_cortex_pgvector.py --apply`. Done on 2026-12-18: 4,027 chunks.
2. **Turn on only this step** in the deployment's `serve_ask_naren.py`:
   `setup=SetupJobs.from_env(steps=("docs",))`, with `PRODUCT_DOCS = False`.
3. **Run it**, then follow it as before:

   ```bash
   curl -X POST -H "Authorization: Bearer $TOKEN" https://<ask-naren>/admin/setup/docs
   curl -H "Authorization: Bearer $TOKEN" https://<ask-naren>/admin/setup   # until status != running
   ```

4. **Turn `PRODUCT_DOCS` on and setup off**, redeploy, and check `GET /experts` says
   `docs: true`.

It refuses, before writing anything, if the target holds no Brain, if any migration but `0004` is
pending, or if `cortex_chunks` there already holds a row (once filled, the daily load keeps it
current). The copy is one transaction, rolled back unless the count and a checksum of every
chunk's key and embedding hash equal the source's. It runs while Ask Naren is serving: the
service reads the table only with `PRODUCT_DOCS` on. Rehearsed 2026-12-18 on a throwaway
database on staging: 4,027 copied and matched, a second run refused.

## Connecting

RDS certificates are signed by Amazon's own authorities, which default trust stores lack.
`rds-global-bundle.pem` (public, from `truststore.pki.rds.amazonaws.com`) is that bundle.
`ask_naren.db.connection_url` upgrades every RDS URL to `sslmode=verify-full` against it.
The web app ships the same file at `db/certs/rds-global-bundle.pem` and names it in its URL:
`...?sslmode=verify-full&sslrootcert=<path to that file>`. Without it, node-postgres refuses
the connection (measured), which is the correct failure.

A non-RDS URL that asks for `verify-full` (the web app's Neon URL) is given certifi's public
authorities, because Python's libpq has no usable default store in a container.

## Switching back

`DATABASE_URL` decides. Point it at a Neon Brain (which has no `vector_store` row) and the
service searches Pinecone exactly as before.

## Locally, without RDS

`docker-compose.yml` here runs `pgvector/pgvector:0.8.1-pg16` on `127.0.0.1:5433`, with no
password (trust login, reachable from this machine only). Point
`ASK_NAREN_PG_TEST_URL` at it to run the integration tests in
`tests/test_ask_naren_pgvector.py` (skipped when unset). Each test uses its own scratch
schema and drops it, so pointing them at staging is also safe.

## Measured on staging (2026-11-23)

A rehearsal with the pre-rebuild Brain (12,444 pairs, 6,496 answerable): the copy took about
two minutes from a laptop in India; `/verify` passed every check; one exact top-20 search over
the answerable vectors was about 100 ms of database time (`EXPLAIN ANALYZE`), plus a ~205 ms
round trip from that laptop. These are one-day planning figures, not a speed claim.
