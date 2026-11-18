-- 기존 업로드 파일의 파싱 작업은 소급 생성하지 않는다.
CREATE TABLE project_file_parsing_jobs (
    job_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    file_id BIGINT NOT NULL UNIQUE REFERENCES project_files (id),
    status VARCHAR(30) NOT NULL DEFAULT 'PENDING'
        CHECK (status IN ('PENDING', 'PROCESSING', 'SUCCEEDED', 'FAILED')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
