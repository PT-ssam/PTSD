BEGIN;
ALTER TABLE persona_fields ADD COLUMN required_for_initial BOOLEAN NOT NULL DEFAULT FALSE;

-- 기본 코드가 삭제·변경된 DB는 불완전한 필수 목록으로 전환하지 않는다.
DO $$
DECLARE
    marked_count integer;
BEGIN
    UPDATE persona_fields SET required_for_initial = TRUE
    WHERE code IN ('FINANCE', 'TECHNOLOGY', 'SECURITY', 'DOMAIN', 'OPERATIONS');
    GET DIAGNOSTICS marked_count = ROW_COUNT;
    IF marked_count <> 5 THEN
        RAISE EXCEPTION '023: 기본 페르소나 분야 5개가 필요합니다 (일치: %개).', marked_count;
    END IF;
END
$$;
COMMIT;
