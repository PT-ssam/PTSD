BEGIN;

-- 기존 세션의 구성과 참여자는 추정해서 채우지 않는다.
ALTER TABLE sessions ADD COLUMN persona_set_id BIGINT REFERENCES persona_sets (persona_set_id);

CREATE TABLE session_personas (
    session_id BIGINT NOT NULL REFERENCES sessions (id),
    persona_id BIGINT NOT NULL REFERENCES personas (persona_id),
    PRIMARY KEY (session_id, persona_id)
);

COMMIT;
