CREATE TABLE IF NOT EXISTS session_question_bookmarks (
    session_id BIGINT NOT NULL REFERENCES session_reports (session_id) ON DELETE CASCADE,
    question_ref TEXT NOT NULL CHECK (question_ref ~ '[^[:space:]]'),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (session_id, question_ref)
);
