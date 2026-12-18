-- 0004: Cortex product-doc chunks (ADR 0020), and the login that keeps them current.
--
-- One row per chunk of Joveo's published product documentation, mirrored from the SQLite store
-- ops/chunk_cortex.py builds (Brain/cortex_kb/chunks.db, table `chunks`) by
-- ops/load_cortex_pgvector.py, which ops/cortex_daily.sh runs once a day. Same columns, same
-- names; the loader adds two of its own (embedding_sha256, loaded_at).
--
-- The embedding is gemini-embedding-2 at 3072 dims, the Brain's own embedding space, so one
-- query vector searches these and brain.trigger_vectors alike. It is NOT normalised here;
-- `<=>` (cosine distance) does not care.
--
-- SAME STORAGE CHOICES AS 0002_trigger_vectors.sql, for the same reasons:
--   * `extensions.vector(3072)`, NO ANN INDEX. pgvector's HNSW and IVFFlat stop at 2,000
--     dimensions for `vector`; at a few thousand rows an exact scan is fast enough and exact.
--     If this grows past that, add an HNSW index on a `halfvec(3072)` expression.
--   * STORAGE EXTERNAL: ~12 KB per vector, out of line anyway; floats barely compress.
--
-- created_at and page_updated_at are TEXT, copied verbatim (ISO-8601 from chunk_cortex.py and
-- from Cortex), because the loader compares them to the SQLite values to decide what changed.
-- A timestamptz round trip could reformat them and rewrite every row every day. Cast when
-- reading: `page_updated_at::timestamptz`.

create table if not exists brain.cortex_chunks (
    chunk_key          text primary key,       -- sha256(project, slug_path, breadcrumb, text)
    project            text not null,
    slug_path          text not null,
    ordinal            integer not null,
    title              text,
    url                text,
    section            text,
    breadcrumb         text not null,
    text               text not null,
    context            text not null,           -- the model-written topic line
    embedding          extensions.vector(3072) not null,
    model              text not null,
    created_at         text not null,
    product_name       text,
    page_kind          text,                    -- content | release-notes | faq | support | api
    node_type          text,                    -- page | category | api_endpoint
    chunk_type         text,                    -- section | faq_question | api_endpoint
    feature_area       text,
    node_id            text,
    page_updated_at    text,
    page_content_hash  text,
    -- SHA-256 of the float32 bytes in the SQLite store: how the loader knows an embedding is
    -- unchanged without reading 4,000 vectors back. It never rewrites an embedding whose hash
    -- matches.
    embedding_sha256   text not null,
    loaded_at          timestamptz not null default now()
);

alter table brain.cortex_chunks alter column embedding set storage external;

-- The same two indexes the SQLite store has: a page's chunks, and the search's filters.
create index if not exists cortex_chunks_page on brain.cortex_chunks (project, slug_path);
create index if not exists cortex_chunks_filter on brain.cortex_chunks (project, page_kind, chunk_type);

-- ask_naren_cortex_loader: the login ops/load_cortex_pgvector.py writes with, from the daily job.
--
-- SQL-CREATED, NEVER IN THE AWS CONSOLE, and never the master user (same rule as 0003, ADR 0012):
-- a job that runs unattended every day should hold a login that can change this one table and
-- nothing else. grants.sql gives it exactly that. ask_naren_service stays read-only and only
-- READS this table.
--
-- The password is NOT set here, so none is ever in this repository. After this migration:
--     ALTER ROLE ask_naren_cortex_loader PASSWORD '<generated>';
-- and put that login's URL in the job's Brain/.env as ASK_NAREN_CORTEX_LOADER_URL.

do $$
begin
  if not exists (select from pg_roles where rolname = 'ask_naren_cortex_loader') then
    create role ask_naren_cortex_loader login nosuperuser nocreatedb nocreaterole nobypassrls
      noinherit connection limit 2;
  end if;
end $$;

alter role ask_naren_cortex_loader set search_path = brain, extensions;
-- One reconcile is one transaction: a first load writes ~4,000 rows of ~12 KB, a daily run a
-- handful. Waiting on a lock longer than this means something else is wrong.
alter role ask_naren_cortex_loader set statement_timeout = '10min';
alter role ask_naren_cortex_loader set lock_timeout = '30s';
