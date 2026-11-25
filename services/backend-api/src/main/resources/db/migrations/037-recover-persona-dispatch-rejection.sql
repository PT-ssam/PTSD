BEGIN;

-- 신규 BE가 거절 작업을 기록하기 전에 적용한다.
ALTER TABLE persona_generation_jobs
    ADD COLUMN IF NOT EXISTS dispatch_rejection_retry_at TIMESTAMPTZ;

CREATE INDEX IF NOT EXISTS persona_generation_jobs_rejection_idx
    ON persona_generation_jobs (dispatch_rejection_retry_at, persona_generation_job_id)
    WHERE status = 'PENDING' AND dispatch_rejection_retry_at IS NOT NULL;

COMMIT;
