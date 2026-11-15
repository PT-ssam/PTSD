-- 기존 배포 DB의 회원에게 USER 역할을 부여한다.
BEGIN;

CREATE TYPE user_role AS ENUM ('USER', 'ADMIN');

ALTER TABLE users ADD COLUMN role user_role NOT NULL DEFAULT 'USER';

COMMIT;
