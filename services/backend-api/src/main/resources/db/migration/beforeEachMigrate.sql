-- V004의 프로젝트 삭제 이력은 보관하되 계정 알림으로 노출하지 않는다.
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = current_schema() AND table_name = 'user_notifications'
          AND column_name = 'project_title'
    ) THEN
        RETURN;
    END IF;

    -- V005와 같은 트랜잭션에서 FK가 생길 때까지 삭제·삽입을 막는다.
    LOCK TABLE projects, user_notifications IN SHARE ROW EXCLUSIVE MODE;

    IF EXISTS (
        SELECT 1 FROM user_notifications n
        WHERE NOT EXISTS (SELECT 1 FROM projects p WHERE p.id = n.project_id)
    ) THEN
        CREATE TABLE IF NOT EXISTS archived_orphan_notifications (
            LIKE user_notifications,
            PRIMARY KEY (notification_id),
            FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
        );

        WITH archived AS (
            DELETE FROM user_notifications n
            WHERE NOT EXISTS (SELECT 1 FROM projects p WHERE p.id = n.project_id)
            RETURNING *
        )
        INSERT INTO archived_orphan_notifications SELECT * FROM archived;
    END IF;
END;
$$;
