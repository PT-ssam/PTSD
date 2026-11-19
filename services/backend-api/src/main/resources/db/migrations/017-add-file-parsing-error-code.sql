-- 기존 실패 작업의 원인은 알 수 없으므로 NULL로 유지한다.
ALTER TABLE project_file_parsing_jobs ADD COLUMN error_code VARCHAR(64);
