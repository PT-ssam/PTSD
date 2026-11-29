ALTER TABLE projects
    ADD COLUMN IF NOT EXISTS analysis_attempt BIGINT NOT NULL DEFAULT 1 CHECK (analysis_attempt >= 1);

ALTER TABLE project_file_parsing_jobs
    ADD COLUMN IF NOT EXISTS doc_json_key TEXT CHECK (doc_json_key ~ '[^[:space:]]');
