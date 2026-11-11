-- 기존 PENDING 작업도 배포 후 바로 전송할 수 있도록 기본값을 둔다.
ALTER TABLE project_document_jobs
    ADD COLUMN IF NOT EXISTS next_dispatch_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP;

CREATE INDEX IF NOT EXISTS project_document_jobs_pending_dispatch_idx
    ON project_document_jobs (next_dispatch_at, job_id) WHERE status = 'PENDING';
