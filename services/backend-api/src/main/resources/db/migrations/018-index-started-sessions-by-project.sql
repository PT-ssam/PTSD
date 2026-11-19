-- 프로젝트 목록에서 실제 시작한 회차 수와 최근 시작 시각을 조회한다.
CREATE INDEX sessions_started_by_project_idx
    ON sessions (project_id, started_at) WHERE started_at IS NOT NULL;
