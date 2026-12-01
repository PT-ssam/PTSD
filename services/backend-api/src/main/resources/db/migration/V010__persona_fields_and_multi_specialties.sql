-- PTSD-272 1단위: 신규 대분야 선등록(비활성) + 위원-세부분야 다중 연결 테이블 신설 + 기존 단일 선택 백필.
-- 신규 대분야 활성화 및 시드 전환은 AI(2단위)·BE(3단위) 준비 완료 후 V008에서 수행한다.

INSERT INTO persona_fields (code, name, required_for_initial, is_active) VALUES
    ('BUSINESS', '사업', FALSE, FALSE),
    ('DELIVERY', '수행', FALSE, FALSE)
ON CONFLICT (code) DO NOTHING;

CREATE UNIQUE INDEX IF NOT EXISTS project_persona_specialties_active_name_uq
    ON project_persona_specialties (project_id, persona_field_id, name) WHERE is_active;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'personas_id_project_field_uq'
          AND conrelid = 'personas'::regclass
    ) THEN
        ALTER TABLE personas
            ADD CONSTRAINT personas_id_project_field_uq
            UNIQUE (persona_id, project_id, persona_field_id);
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS persona_specialties (
    persona_id BIGINT NOT NULL,
    project_id BIGINT NOT NULL,
    persona_field_id BIGINT NOT NULL,
    project_persona_specialty_id BIGINT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (persona_id, project_persona_specialty_id),
    FOREIGN KEY (persona_id, project_id, persona_field_id)
        REFERENCES personas (persona_id, project_id, persona_field_id) ON DELETE CASCADE,
    FOREIGN KEY (project_id, persona_field_id, project_persona_specialty_id)
        REFERENCES project_persona_specialties (project_id, persona_field_id, project_persona_specialty_id)
);

CREATE INDEX IF NOT EXISTS persona_specialties_project_field_idx
    ON persona_specialties (project_id, persona_field_id);

-- 기존 단일 세부분야를 다중 연결 테이블로 이관한다.
INSERT INTO persona_specialties (persona_id, project_id, persona_field_id, project_persona_specialty_id)
SELECT persona_id, project_id, persona_field_id, project_persona_specialty_id
FROM personas
WHERE project_persona_specialty_id IS NOT NULL
ON CONFLICT (persona_id, project_persona_specialty_id) DO NOTHING;
