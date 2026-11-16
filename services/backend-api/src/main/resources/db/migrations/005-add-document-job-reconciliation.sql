ALTER TABLE project_document_jobs
    ADD COLUMN IF NOT EXISTS next_reconcile_at TIMESTAMPTZ;

UPDATE project_document_jobs
SET next_reconcile_at = CURRENT_TIMESTAMP
WHERE status = 'DISPATCHED' AND next_reconcile_at IS NULL;

CREATE INDEX IF NOT EXISTS project_document_jobs_reconcile_idx
    ON project_document_jobs (next_reconcile_at NULLS FIRST, job_id) WHERE status = 'DISPATCHED';
