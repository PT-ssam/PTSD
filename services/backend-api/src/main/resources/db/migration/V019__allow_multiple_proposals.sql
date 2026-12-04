-- 기존 파일과 작업 스냅샷은 유지하고 활성 파일 고유 인덱스만 교체한다.
DROP INDEX project_files_single_type_uq;
DROP INDEX project_files_content_identity_uq;

CREATE UNIQUE INDEX project_files_single_type_uq
    ON project_files (project_id, file_type)
    WHERE deleted_at IS NULL AND file_type = 'EXPECTED_QA';

-- 단일 파일 종류의 ON CONFLICT arbiter와 경쟁하지 않도록 복수 파일 종류에만 적용한다.
CREATE UNIQUE INDEX project_files_content_identity_uq
    ON project_files (project_id, file_type, content_sha256, file_extension)
    WHERE deleted_at IS NULL AND file_type IN ('RFP', 'PROPOSAL', 'ADDITIONAL');
