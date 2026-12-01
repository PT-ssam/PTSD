-- 한 번 실행할 때 최대 1,000건을 채운다. 잠겨 있는 질문은 다음 실행에서 처리한다.
WITH batch AS (
    SELECT q.id, sp.session_id
    FROM questions q
    JOIN session_personas sp ON sp.persona_id = q.persona_id
                            AND sp.session_id::text = q.metadata->>'sessionId'
    WHERE q.session_id IS NULL
    ORDER BY q.id
    LIMIT 1000
    FOR UPDATE OF q SKIP LOCKED
)
UPDATE questions q
SET session_id = batch.session_id
FROM batch
WHERE q.id = batch.id;
