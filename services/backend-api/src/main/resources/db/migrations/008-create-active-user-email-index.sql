-- 새 BE 배포 전 기존 이메일 제약을 유지한 채 실행한다. 트랜잭션으로 감싸지 않는다.
-- 빌드가 실패해 INVALID 인덱스가 남으면 삭제한 뒤 다시 실행한다.
CREATE UNIQUE INDEX CONCURRENTLY users_active_email_uq ON users (email) WHERE deleted_at IS NULL;
