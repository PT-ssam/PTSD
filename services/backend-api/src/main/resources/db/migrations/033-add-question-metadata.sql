ALTER TABLE questions
    ADD COLUMN priority INTEGER NOT NULL DEFAULT 1,
    ADD COLUMN metadata JSONB NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(metadata) = 'object');
