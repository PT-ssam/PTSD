-- PTSD-272 3단위: 신규 5대분야(사업·기술·수행·재무·운영) 활성화, 구 보안·도메인 비활성화(보존), 고정 4분야 시드 트리거 전환.

UPDATE persona_fields
SET is_active = TRUE, required_for_initial = TRUE, updated_at = CURRENT_TIMESTAMP
WHERE code IN ('BUSINESS', 'TECHNOLOGY', 'DELIVERY', 'FINANCE', 'OPERATIONS');

UPDATE persona_fields
SET is_active = FALSE, required_for_initial = FALSE, updated_at = CURRENT_TIMESTAMP
WHERE code IN ('SECURITY', 'DOMAIN');

CREATE OR REPLACE FUNCTION seed_new_project_persona_specialties() RETURNS trigger LANGUAGE plpgsql AS '
BEGIN
    INSERT INTO project_persona_specialties (project_id, persona_field_id, name)
    SELECT NEW.id, f.persona_field_id, preset.name
    FROM (VALUES
        (''BUSINESS'', ARRAY[''필요성·목적'', ''대상·요구'', ''목표·성과'', ''범위·결과물'']),
        (''DELIVERY'', ARRAY[''인력·자원'', ''일정·절차'', ''책임·변경관리'']),
        (''FINANCE'', ARRAY[''사업비 산정'', ''비용누락·변동'', ''경제성·효과'']),
        (''OPERATIONS'', ARRAY[''인수·전환'', ''교육·활용'', ''유지·지원''])
    ) AS defaults(code, names)
    JOIN persona_fields f ON f.code = defaults.code AND f.is_active
    CROSS JOIN LATERAL unnest(defaults.names) WITH ORDINALITY AS preset(name, ordinal)
    ORDER BY f.persona_field_id, preset.ordinal
    ON CONFLICT (project_id, persona_field_id, name) WHERE is_active DO NOTHING;
    RETURN NEW;
END;
';

-- 기존 프로젝트(V011 이전 생성)에도 신규 고정 4개 대분야 세부분야를 멱등 백필한다.
-- 미백필 시 기존 프로젝트에서 사업/수행 위원 추가 시 세부분야 목록이 비어 저장 불가 문제가 발생한다.
INSERT INTO project_persona_specialties (project_id, persona_field_id, name)
SELECT p.id, f.persona_field_id, preset.name
FROM projects p
CROSS JOIN (VALUES
    ('BUSINESS', ARRAY['필요성·목적', '대상·요구', '목표·성과', '범위·결과물']),
    ('DELIVERY', ARRAY['인력·자원', '일정·절차', '책임·변경관리']),
    ('FINANCE', ARRAY['사업비 산정', '비용누락·변동', '경제성·효과']),
    ('OPERATIONS', ARRAY['인수·전환', '교육·활용', '유지·지원'])
) AS defaults(code, names)
JOIN persona_fields f ON f.code = defaults.code AND f.is_active
CROSS JOIN LATERAL unnest(defaults.names) WITH ORDINALITY AS preset(name, ordinal)
WHERE p.deleted_at IS NULL
ORDER BY p.id, f.persona_field_id, preset.ordinal
ON CONFLICT (project_id, persona_field_id, name) WHERE is_active DO NOTHING;
