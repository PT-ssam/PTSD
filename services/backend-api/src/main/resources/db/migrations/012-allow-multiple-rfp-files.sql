-- 기존 파일 행과 storage_key 유니크 제약을 유지하며 RFP 복수 등록을 허용한다.
-- 구버전 BE의 ON CONFLICT 구문과 호환되지 않으므로 업로드를 중단하고
-- 구버전 인스턴스를 종료한 뒤 적용한다. 145/146/147 검증 후 업로드를 재개한다.
BEGIN;
CREATE UNIQUE INDEX project_files_single_type_uq
    ON project_files (project_id, file_type) WHERE file_type <> 'RFP';

-- RFP를 포함한 프로젝트 전체 파일 조회와 업로드 상태 검사에 사용한다.
CREATE INDEX project_files_project_type_id_idx
    ON project_files (project_id, file_type, id);
ALTER TABLE project_files DROP CONSTRAINT project_files_project_id_file_type_key;
COMMIT;
