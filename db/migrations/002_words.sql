-- Word search next to the vectors. Embeddings are weak on exact terms: error codes, port numbers, product names.
-- The column fills itself from the text, so ingestion doesn't change.

ALTER TABLE chunks ADD COLUMN words tsvector
    GENERATED ALWAYS AS (to_tsvector('english', section_path || ' ' || text)) STORED;

CREATE INDEX chunks_by_words ON chunks USING gin (words);
