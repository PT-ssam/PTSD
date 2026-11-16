-- 기존 회원과 배포 전 발급된 토큰의 인증 버전은 0에서 시작한다.
ALTER TABLE users ADD COLUMN auth_version INTEGER NOT NULL DEFAULT 0;
