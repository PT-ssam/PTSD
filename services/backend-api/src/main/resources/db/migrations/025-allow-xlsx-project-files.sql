BEGIN;
ALTER TABLE project_files DROP CONSTRAINT project_files_file_extension_check;
ALTER TABLE project_files ADD CONSTRAINT project_files_file_extension_check
    CHECK (file_extension IN ('pdf', 'hwp', 'hwpx', 'doc', 'docx', 'ppt', 'pptx', 'xlsx', 'md', 'txt'));
COMMIT;
