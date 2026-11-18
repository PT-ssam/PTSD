BEGIN;

ALTER TABLE project_file_parsing_jobs
    ADD COLUMN dispatch_attempts INTEGER NOT NULL DEFAULT 0 CHECK (dispatch_attempts >= 0),
    ADD COLUMN next_dispatch_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP;

CREATE INDEX project_file_parsing_jobs_pending_dispatch_idx
    ON project_file_parsing_jobs (next_dispatch_at, job_id) WHERE status = 'PENDING';

COMMIT;
