BEGIN;

CREATE TABLE project_file_embedding_jobs (
    job_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    file_id BIGINT NOT NULL UNIQUE REFERENCES project_file_parsing_jobs (file_id) ON DELETE CASCADE,
    status VARCHAR(30) NOT NULL DEFAULT 'PENDING'
        CHECK (status IN ('PENDING', 'PROCESSING', 'SUCCEEDED', 'FAILED')),
    error_code VARCHAR(64),
    dispatch_attempts INTEGER NOT NULL DEFAULT 0 CHECK (dispatch_attempts >= 0),
    next_dispatch_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT file_embedding_result_ck CHECK (
        (status <> 'FAILED' AND error_code IS NULL)
        OR (status = 'FAILED' AND error_code IS NOT NULL AND error_code ~ '^[A-Z][A-Z0-9_]{0,63}$')
    )
);

CREATE INDEX file_embedding_dispatch_idx
    ON project_file_embedding_jobs (next_dispatch_at, job_id)
    WHERE status IN ('PENDING', 'PROCESSING');

COMMIT;
