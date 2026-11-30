-- 013 적용 후, 구버전 BE 및 업로드 요청을 중단하고 한 번 적용한다.
-- schema.sql로 새 DB를 만드는 환경에서는 실행하지 않는다.
-- 확인된 키: projects/{projectId}/{type}/{sha256}.{extension}
-- 옛 발표자료 교체 키: projects/{projectId}/PRESENTATION/{UUID}/{sha256}.{extension}
-- 013은 타입만 ADDITIONAL로 변경했으므로 옛 PRESENTATION 경로를 그대로 인정한다.
-- S3 객체·storage_key·분석 작업 files 스냅샷은 변경하지 않는다.
-- 해시 없는 키/알 수 없는 레이아웃은 내용 해시를 추측하지 않고 전체 롤백한다.
BEGIN;
LOCK TABLE project_files IN ACCESS EXCLUSIVE MODE;

DO $$
BEGIN
    IF EXISTS (
        SELECT 1
        FROM project_files f
        LEFT JOIN LATERAL regexp_match(f.storage_key,
            '^projects/([1-9][0-9]*)/(RFP|PROPOSAL|EXPECTED_QA|ADDITIONAL|PRESENTATION)/(([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})/)?([0-9a-f]{64})[.](pdf|hwp|hwpx|doc|docx|ppt|pptx|md|txt)$') AS parsed(parts) ON true
        WHERE parsed.parts IS NULL
           OR parsed.parts[1] <> f.project_id::text
           OR NOT (parsed.parts[2] = f.file_type::text
                   OR (f.file_type = 'ADDITIONAL' AND parsed.parts[2] = 'PRESENTATION'))
           OR (parsed.parts[3] IS NOT NULL AND parsed.parts[2] <> 'PRESENTATION')
    ) THEN
        RAISE EXCEPTION '014: 지원하지 않는 storage_key 또는 프로젝트/종류 불일치. 원본 내용 확인 없이 해시를 복원할 수 없어 중단합니다.';
    END IF;
END $$;

ALTER TABLE project_files ADD COLUMN content_sha256 VARCHAR(64);
ALTER TABLE project_files ADD COLUMN file_extension VARCHAR(5);
UPDATE project_files
SET content_sha256 = substring(storage_key FROM '([0-9a-f]{64})[.][a-z]+$'),
    file_extension = substring(storage_key FROM '[.]([a-z]+)$');

-- 같은 내용의 옛 교체 키가 여러 행이면 자동 삭제/병합하지 않는다.
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM project_files
        WHERE file_type IN ('RFP', 'ADDITIONAL')
        GROUP BY project_id, file_type, content_sha256, file_extension
        HAVING count(*) > 1
    ) THEN
        RAISE EXCEPTION '014: 중복 내용 식별자가 있습니다. 기존 행과 스냅샷을 보존하기 위해 자동 병합 없이 중단합니다.';
    END IF;
END $$;

ALTER TABLE project_files
    ALTER COLUMN content_sha256 SET NOT NULL,
    ALTER COLUMN file_extension SET NOT NULL,
    ADD CONSTRAINT project_files_content_sha256_check CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
    ADD CONSTRAINT project_files_file_extension_check CHECK (file_extension IN ('pdf', 'hwp', 'hwpx', 'doc', 'docx', 'ppt', 'pptx', 'md', 'txt'));
CREATE UNIQUE INDEX project_files_content_identity_uq
    ON project_files (project_id, file_type, content_sha256, file_extension)
    WHERE file_type IN ('RFP', 'ADDITIONAL');
COMMIT;
