-- 기존 알림의 ID, 읽음 시각, 중복 방지 키를 유지하고 표시 정보만 옮긴다.
DO $migration$
BEGIN
    -- 최신 schema.sql로 초기화한 로컬 DB에는 이미 payload가 있다.
    IF EXISTS (SELECT 1 FROM pg_attribute
               WHERE attrelid = 'user_notifications'::regclass AND attname = 'project_title' AND NOT attisdropped) THEN
        ALTER TABLE user_notifications ADD COLUMN payload JSONB NOT NULL DEFAULT '{}'::jsonb
            CHECK (jsonb_typeof(payload) = 'object');

        UPDATE user_notifications
        SET payload = jsonb_strip_nulls(jsonb_build_object(
            'projectTitle', project_title, 'sessionId', session_id::text, 'sessionMode', session_mode,
            'sessionSeq', session_seq, 'personaSetId', persona_set_id::text
        ));

        ALTER TABLE user_notifications
            ALTER COLUMN project_id DROP NOT NULL,
            ADD FOREIGN KEY (project_id) REFERENCES projects (id) ON DELETE CASCADE,
            DROP COLUMN project_title, DROP COLUMN session_id, DROP COLUMN session_mode,
            DROP COLUMN session_seq, DROP COLUMN persona_set_id;
    END IF;
END
$migration$;
