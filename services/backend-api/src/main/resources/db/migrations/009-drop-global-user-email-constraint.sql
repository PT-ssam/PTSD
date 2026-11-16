-- 008 적용 및 모든 BE 파드의 활성 회원 조회 전환 후 실행한다.
-- 재가입을 허용한 뒤에는 이메일로 전체 계정을 단건 조회하는 버전으로 롤백할 수 없다.
BEGIN;
SET LOCAL lock_timeout = '2s';

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_index
        WHERE indexrelid = to_regclass('users_active_email_uq')
          AND indrelid = 'users'::regclass AND indisvalid AND indisunique
    ) THEN
        RAISE EXCEPTION '008의 활성 회원 이메일 인덱스가 유효해야 합니다.';
    END IF;
END;
$$;

ALTER TABLE users DROP CONSTRAINT users_email_key;

COMMIT;
