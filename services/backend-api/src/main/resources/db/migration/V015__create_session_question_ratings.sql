CREATE TABLE IF NOT EXISTS session_question_ratings (
    session_id BIGINT NOT NULL REFERENCES session_reports (session_id) ON DELETE CASCADE,
    question_ref TEXT NOT NULL CHECK (question_ref ~ '[^[:space:]]'),
    rating TEXT NOT NULL CHECK (rating IN ('LIKE', 'DISLIKE')),
    reason TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (session_id, question_ref)
);
