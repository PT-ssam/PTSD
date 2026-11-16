-- 기존 DB에는 이 파일을 한 번 적용한 뒤 백엔드를 배포한다.
CREATE TABLE project_document_jobs (
    job_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id BIGINT NOT NULL UNIQUE REFERENCES projects (id),
    status VARCHAR(30) NOT NULL DEFAULT 'PENDING'
        CHECK (status IN ('PENDING', 'DISPATCHED', 'SUCCEEDED', 'FAILED')),
    files JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
