-- schema.sql로 새 DB를 만드는 환경에서는 별도로 실행하지 않는다.
-- 기존 DB는 구버전 BE와 업로드 요청을 중단한 뒤 한 번 적용한다.
-- 기존 S3 객체 키와 이미 생성된 분석 작업 스냅샷은 변경하지 않는다.
BEGIN;
LOCK TABLE projects, project_files IN ACCESS EXCLUSIVE MODE;

-- 옛 PRESENTATION 키로 업로드 중인 프로젝트는 먼저 등록을 완료한다.
-- 그대로 이름을 바꾸면 같은 파일의 재시도 키가 달라져 중복 등록될 수 있다.
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM project_files f JOIN projects p ON p.id = f.project_id
        WHERE f.file_type = 'PRESENTATION' AND p.status = 'UPLOADING'
    ) THEN
        RAISE EXCEPTION '발표자료가 있는 업로드 중 프로젝트를 정리한 뒤 013을 적용하세요.';
    END IF;
END $$;

ALTER TYPE project_file_type RENAME VALUE 'PRESENTATION' TO 'ADDITIONAL';
DROP INDEX project_files_single_type_uq;
CREATE UNIQUE INDEX project_files_single_type_uq
    ON project_files (project_id, file_type) WHERE file_type IN ('PROPOSAL', 'EXPECTED_QA');
COMMIT;
