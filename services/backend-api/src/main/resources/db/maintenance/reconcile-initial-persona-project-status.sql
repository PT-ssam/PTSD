BEGIN;

-- 이미 공개됐고 최초 위원 다섯 명의 질문까지 저장된 프로젝트를 복구한다.
UPDATE projects p
SET status = 'READY', updated_at = CURRENT_TIMESTAMP
FROM persona_sets s JOIN persona_generation_jobs j USING (persona_set_id)
WHERE p.status = 'PROCESSING' AND p.initial_persona_set_id = s.persona_set_id
    AND s.project_id = p.id AND s.revision_key IS NULL AND j.status = 'SUCCEEDED'
    AND (
        SELECT count(*) = 5 AND bool_and(person.project_id = p.id
            AND person.prompt IS NOT NULL AND person.prompt ~ '[^[:space:]]'
            AND EXISTS (SELECT 1 FROM questions q WHERE q.persona_id = person.persona_id))
        FROM persona_set_members m JOIN personas person USING (persona_id)
        WHERE m.persona_set_id = s.persona_set_id
    );

-- 최초 구성이 공개되지 않았고 최초 작업이 모두 실패한 프로젝트만 보정한다.
UPDATE projects p
SET status = 'FAILED', updated_at = CURRENT_TIMESTAMP
WHERE p.status = 'PROCESSING' AND p.initial_persona_set_id IS NULL
    AND (
        SELECT bool_and(j.status = 'FAILED')
        FROM persona_sets s LEFT JOIN persona_generation_jobs j USING (persona_set_id)
        WHERE s.project_id = p.id AND s.revision_key IS NULL
        HAVING count(*) = count(j.persona_generation_job_id)
    );

COMMIT;
