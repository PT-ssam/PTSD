INSERT INTO persona_positions (code, name) VALUES
    ('PRACTITIONER', '실무진'),
    ('TEAM_LEAD', '팀장'),
    ('C_LEVEL', '임원'),
    ('PROFESSOR', '대학교수')
ON CONFLICT (code) DO UPDATE SET name = EXCLUDED.name
WHERE persona_positions.name IS DISTINCT FROM EXCLUDED.name;

-- 기존 위원의 FK를 유지하고 개발용 직책은 신규 선택지에서 제외한다.
UPDATE persona_positions SET is_active = FALSE WHERE code = 'DEV_SEED' AND is_active;
