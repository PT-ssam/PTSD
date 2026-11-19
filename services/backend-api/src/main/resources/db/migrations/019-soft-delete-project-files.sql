-- 018 적용 후 구버전 업로드 요청을 중단하고 한 번 적용한다.
-- 기존 파일은 활성 상태로 유지하며 삭제된 파일의 ID와 S3 키를 보존한다.
BEGIN;
ALTER TABLE project_files ADD COLUMN deleted_at TIMESTAMPTZ;

DROP INDEX project_files_single_type_uq;
DROP INDEX project_files_content_identity_uq;
CREATE UNIQUE INDEX project_files_single_type_uq
    ON project_files (project_id, file_type)
    WHERE deleted_at IS NULL AND file_type IN ('PROPOSAL', 'EXPECTED_QA');

CREATE UNIQUE INDEX project_files_content_identity_uq
    ON project_files (project_id, file_type, content_sha256, file_extension)
    WHERE deleted_at IS NULL AND file_type IN ('RFP', 'ADDITIONAL');
COMMIT;
