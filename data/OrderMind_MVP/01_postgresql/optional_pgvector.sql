-- Optional. Run after load.sql on a server with pgvector installed.
BEGIN;
CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE ordermind.passage_embeddings (
    chunk_id text REFERENCES ordermind.document_chunks(chunk_id),
    model_id text NOT NULL,
    embedding vector NOT NULL,
    PRIMARY KEY (chunk_id, model_id)
);
COMMIT;
