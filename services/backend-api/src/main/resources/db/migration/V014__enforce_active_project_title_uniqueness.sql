CREATE UNIQUE INDEX IF NOT EXISTS projects_active_title_uq
    ON projects (user_id, title COLLATE "C") WHERE deleted_at IS NULL;
