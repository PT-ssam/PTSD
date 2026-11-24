BEGIN;

ALTER TYPE session_status ADD VALUE 'PAUSED';

CREATE TABLE session_checkpoints (
    session_id BIGINT PRIMARY KEY REFERENCES sessions (id),
    schema_version INTEGER NOT NULL CHECK (schema_version > 0),
    revision BIGINT NOT NULL CHECK (revision > 0),
    snapshot JSONB NOT NULL CHECK (jsonb_typeof(snapshot) = 'object'),
    saved_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    resume_token UUID,
    resume_until TIMESTAMPTZ,
    CHECK ((resume_token IS NULL) = (resume_until IS NULL))
);

COMMIT;
