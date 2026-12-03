ALTER TABLE field_data ADD COLUMN IF NOT EXISTS result VARCHAR(7) NOT NULL DEFAULT 'UNKNOWN'
    CONSTRAINT field_data_result_check CHECK (result IN ('WIN', 'LOSE', 'UNKNOWN'));

CREATE INDEX IF NOT EXISTS field_data_trash_idx
    ON field_data (user_id, deleted_at DESC, id DESC) WHERE deleted_at IS NOT NULL;

CREATE INDEX IF NOT EXISTS personas_field_data_link_idx
    ON personas (field_data_id, project_id) WHERE field_data_id IS NOT NULL;

ALTER TABLE field_data ADD COLUMN IF NOT EXISTS question_version BIGINT NOT NULL DEFAULT 0;
ALTER TABLE personas ADD COLUMN IF NOT EXISTS field_data_question_version BIGINT NOT NULL DEFAULT 0;
