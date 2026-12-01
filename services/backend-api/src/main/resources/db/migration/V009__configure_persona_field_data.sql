ALTER TABLE personas ADD COLUMN IF NOT EXISTS field_data_id BIGINT REFERENCES field_data (id);

-- 회차에서 즉석으로 나온 질문은 다음 회차의 준비 질문에 포함하지 않는다.
ALTER TABLE questions ADD COLUMN IF NOT EXISTS session_id BIGINT REFERENCES sessions (id);

-- 구버전 BE가 session_id 없이 저장한 동적 질문도 제외한다.
CREATE OR REPLACE VIEW prepared_questions AS
SELECT id, persona_id, question_text, priority, metadata
FROM questions
WHERE session_id IS NULL
  AND priority <> 0
  AND metadata->>'sessionId' IS NULL
  AND COALESCE(metadata->>'kind', '') NOT IN ('FOLLOWUP', 'INTERRUPTION')
  AND metadata->>'origin' IS DISTINCT FROM 'DYNAMIC';
