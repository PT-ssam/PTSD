ALTER TABLE evaluation_jobs
    ADD COLUMN IF NOT EXISTS progress_attempt_no INTEGER CHECK (progress_attempt_no >= 1),
    ADD COLUMN IF NOT EXISTS progress_percent INTEGER CHECK (progress_percent BETWEEN 0 AND 99);
