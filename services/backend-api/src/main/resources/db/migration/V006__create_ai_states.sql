-- AI 서버 작업 상태(BE↔AI ID 연결·작업 기록·분석 원본·회차 상태). AI 는 DB 에 직접 접근하지 않고 /internal/ai-states 로만 읽고 쓴다.
CREATE TABLE IF NOT EXISTS ai_states (
    namespace  TEXT NOT NULL,
    state_key  TEXT NOT NULL,
    tag        TEXT,
    body       JSONB NOT NULL,
    version    BIGINT NOT NULL DEFAULT 1,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (namespace, state_key)
);

CREATE INDEX IF NOT EXISTS ai_states_tag_idx ON ai_states (namespace, tag, state_key) WHERE tag IS NOT NULL;
