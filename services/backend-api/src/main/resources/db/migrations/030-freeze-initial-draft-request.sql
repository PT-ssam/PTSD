-- 최초 전송 입력을 보존해 재시도 시 동일한 본문을 사용한다.
ALTER TABLE project_document_jobs ADD COLUMN IF NOT EXISTS initial_draft_request JSONB;
