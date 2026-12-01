CREATE TABLE IF NOT EXISTS session_persona_field_data_links (
    session_id BIGINT NOT NULL,
    persona_id BIGINT NOT NULL,
    field_data_id BIGINT NOT NULL REFERENCES field_data (id),
    PRIMARY KEY (session_id, persona_id),
    FOREIGN KEY (session_id, persona_id) REFERENCES session_personas (session_id, persona_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS session_persona_field_data_links_data_idx
    ON session_persona_field_data_links (field_data_id);
