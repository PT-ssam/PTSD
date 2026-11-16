-- 최초 전송 전에 받은 통지를 구분하고, 최종 실패 코드를 저장한다.
ALTER TABLE project_document_jobs
    ADD COLUMN IF NOT EXISTS dispatch_attempts INTEGER NOT NULL DEFAULT 0 CHECK (dispatch_attempts >= 0),
    ADD COLUMN IF NOT EXISTS error_code VARCHAR(64);
