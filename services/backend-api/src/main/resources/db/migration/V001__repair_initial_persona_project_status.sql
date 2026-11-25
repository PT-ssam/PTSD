-- 롤링 중 구 BE는 최초 구성 ID만 저장하므로 같은 UPDATE에서 상태도 전환한다.
CREATE FUNCTION promote_project_on_initial_persona_publication() RETURNS trigger
LANGUAGE plpgsql
SET search_path FROM CURRENT
AS $$
BEGIN
    IF EXISTS (
        SELECT 1
        FROM persona_sets s
        JOIN persona_generation_jobs j USING (persona_set_id)
        JOIN users u ON u.id = NEW.user_id AND u.deleted_at IS NULL
        WHERE s.persona_set_id = NEW.initial_persona_set_id
          AND s.project_id = NEW.id
          AND s.revision_key IS NULL
          AND j.status = 'SUCCEEDED'
    ) THEN
        NEW.status := 'READY';
        NEW.updated_at := CURRENT_TIMESTAMP;
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER promote_project_on_initial_persona_publication
BEFORE UPDATE OF initial_persona_set_id ON projects
FOR EACH ROW
WHEN (
    OLD.initial_persona_set_id IS NULL
    AND NEW.initial_persona_set_id IS NOT NULL
    AND NEW.status = 'PROCESSING'
    AND NEW.deleted_at IS NULL
)
EXECUTE FUNCTION promote_project_on_initial_persona_publication();

-- 최초 구성이 완료된 휴지통 프로젝트도 복원 뒤 세션을 만들 수 있게 상태만 보정한다.
UPDATE projects p
SET status = 'READY', updated_at = CURRENT_TIMESTAMP
FROM persona_sets s
JOIN persona_generation_jobs j ON j.persona_set_id = s.persona_set_id
WHERE p.status = 'PROCESSING'
  AND p.initial_persona_set_id = s.persona_set_id
  AND s.project_id = p.id
  AND s.revision_key IS NULL
  AND j.status = 'SUCCEEDED'
  AND (
      SELECT count(*) = 5 AND bool_and(person.project_id = p.id
          AND person.prompt ~ '[^[:space:]]' IS TRUE
          AND EXISTS (SELECT 1 FROM questions q WHERE q.persona_id = person.persona_id))
      FROM persona_set_members m
      JOIN personas person USING (persona_id)
      WHERE m.persona_set_id = s.persona_set_id
  )
  AND EXISTS (SELECT 1 FROM users u WHERE u.id = p.user_id AND u.deleted_at IS NULL);
