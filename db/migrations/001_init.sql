-- Documents, their blocks, and the chunks that get searched.
-- scripts/migrate.py runs one statement at a time, because the RDS Data API accepts only one per call.

CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE documents (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id text NOT NULL,
    title        text NOT NULL,
    sha256       text NOT NULL,
    pages        integer NOT NULL,
    source       text NOT NULL,
    status       text NOT NULL CHECK (status IN ('ready', 'failed')),
    created_at   timestamptz NOT NULL DEFAULT now(),
    -- Per workspace: two customers may upload the same file, and neither should learn that the other has it.
    UNIQUE (workspace_id, sha256)
);

-- What extraction found, kept so chunking can be changed and rerun without reading the PDF again.
CREATE TABLE blocks (
    document_id  uuid NOT NULL REFERENCES documents (id) ON DELETE CASCADE,
    position     integer NOT NULL,
    page         integer NOT NULL,
    section_path text NOT NULL,
    kind         text NOT NULL CHECK (kind IN ('text', 'table')),
    text         text NOT NULL,
    PRIMARY KEY (document_id, position)
);

CREATE TABLE chunks (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id  uuid NOT NULL REFERENCES documents (id) ON DELETE CASCADE,
    workspace_id text NOT NULL,
    strategy     text NOT NULL CHECK (strategy IN ('fixed', 'section')),
    position     integer NOT NULL,
    page_start   integer NOT NULL,
    page_end     integer NOT NULL,
    section_path text NOT NULL,
    kind         text NOT NULL CHECK (kind IN ('text', 'table', 'mixed')),
    text         text NOT NULL,
    n_tokens     integer NOT NULL,
    embedding    vector(1024) NOT NULL,
    UNIQUE (document_id, strategy, position)
);

CREATE INDEX chunks_by_workspace ON chunks (workspace_id, strategy);

CREATE INDEX chunks_by_embedding ON chunks USING hnsw (embedding vector_cosine_ops);
