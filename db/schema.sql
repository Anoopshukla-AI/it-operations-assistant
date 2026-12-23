-- IT Operations Assistant — pgvector hybrid RAG schema
-- Run against Postgres with pgvector (docker-compose uses pgvector/pgvector:pg16)
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS sop_chunks (
    id          TEXT PRIMARY KEY,              -- e.g. SOP-001
    title       TEXT NOT NULL,
    body        TEXT NOT NULL,
    embedding   vector(384) NOT NULL,          -- must match app/embeddings.EMBED_DIM
    tsv         tsvector GENERATED ALWAYS AS
                (to_tsvector('english', title || ' ' || body)) STORED,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ANN index for cosine similarity + GIN for BM25-style keyword search
CREATE INDEX IF NOT EXISTS sop_chunks_embedding_idx
    ON sop_chunks USING hnsw (embedding vector_cosine_ops);
CREATE INDEX IF NOT EXISTS sop_chunks_tsv_idx
    ON sop_chunks USING gin (tsv);

-- Audit / HITL queue (one row per ticket run)
CREATE TABLE IF NOT EXISTS ticket_runs (
    trace_id    TEXT PRIMARY KEY,
    category    TEXT,
    status      TEXT NOT NULL,                 -- draft_ready | hitl_queue | approved_and_sent | rejected
    confidence  REAL,
    citations   TEXT[] DEFAULT '{}',
    reasons     TEXT[] DEFAULT '{}',
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
