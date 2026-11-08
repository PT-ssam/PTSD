-- 로컬 테스트 전용 계정. 두 해시 모두 readme의 테스트 비밀번호로 로그인할 수 있다.
INSERT INTO users (email, password, name)
VALUES
    ('session01@example.invalid', '$2y$10$ExYnb7VXBgwGqD8U3paSRuvqzM.17V8qSOrdqvsNzje2DVM4C2An6', '세션 테스트 1'),
    ('session02@example.invalid', '$2y$10$P.Ubh/iADexRWdQWolhtVuZziz7QIn0dMN9AD/PX1B8SlyHXiDPUS', '세션 테스트 2');

-- 이메일로 소유자를 찾고, 깨끗한 로컬 DB에서 프로젝트 ID가 1, 2 순서로 발급되게 한다.
INSERT INTO projects (user_id, title, status)
SELECT u.id, seed.title, 'READY'::project_status
FROM (VALUES
    ('session01@example.invalid', '세션 테스트 프로젝트 1'),
    ('session02@example.invalid', '세션 테스트 프로젝트 2')
) AS seed (email, title)
JOIN users u ON u.email = seed.email
ORDER BY seed.email;
