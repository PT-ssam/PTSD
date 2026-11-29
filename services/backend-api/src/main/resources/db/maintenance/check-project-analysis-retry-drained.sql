-- 재시도 접수를 닫은 뒤 실행한다. 진행 중이거나 늦은 결과를 받을 수 있는 작업이 남으면 점검을 실패시킨다.
DO $guard$
DECLARE
    remaining text;
    require_index boolean := COALESCE(
        NULLIF(current_setting('ptssam.rollback_check_embedding_index', true), ''), 'on'
    )::boolean;
BEGIN
    IF pg_is_in_recovery() THEN
        RAISE EXCEPTION 'Run the project analysis retry drain check on the PostgreSQL primary.';
    END IF;

    WITH retried_projects AS (
        SELECT p.id, p.status FROM projects p
        JOIN users u ON u.id = p.user_id AND u.deleted_at IS NULL
        WHERE p.analysis_attempt > 1
    ), submitted_files AS (
        SELECT f.id FROM retried_projects p
        JOIN project_document_jobs d ON d.project_id = p.id
        CROSS JOIN LATERAL jsonb_array_elements(d.files) AS submitted(file)
        JOIN project_files f ON f.id = (file->>'fileId')::bigint AND f.project_id = p.id
        WHERE f.deleted_at IS NULL
    ), pending AS (
        SELECT 'project' AS stage FROM retried_projects WHERE status = 'PROCESSING'
        UNION ALL
        SELECT 'draft' FROM project_document_jobs d
        JOIN retried_projects p ON p.id = d.project_id
        WHERE d.status IN ('PENDING', 'DISPATCHED')
           OR (d.status = 'FAILED' AND d.error_code = 'AI_JOB_LOST')
        UNION ALL
        SELECT 'questions' FROM persona_generation_jobs j
        JOIN persona_sets s ON s.persona_set_id = j.persona_set_id
        JOIN retried_projects p ON p.id = s.project_id
        WHERE s.revision_key IS NULL
          AND (j.status IN ('PENDING', 'DISPATCHED')
               OR (j.status = 'FAILED' AND j.error_code = 'AI_JOB_LOST'))
        UNION ALL
        SELECT 'parsing' FROM project_file_parsing_jobs j
        JOIN submitted_files f ON f.id = j.file_id
        WHERE j.status IN ('PENDING', 'PROCESSING')
        UNION ALL
        SELECT 'embedding' FROM project_file_embedding_jobs j
        JOIN submitted_files f ON f.id = j.file_id
        WHERE j.status IN ('PENDING', 'PROCESSING')
        UNION ALL
        SELECT 'index' FROM project_file_embedding_jobs j
        JOIN submitted_files f ON f.id = j.file_id
        WHERE require_index AND j.index_status = 'PENDING'
    )
    SELECT string_agg(stage || '=' || amount, ', ' ORDER BY stage) INTO remaining
    FROM (SELECT stage, count(*) AS amount FROM pending GROUP BY stage) counts;

    IF remaining IS NOT NULL THEN
        RAISE EXCEPTION 'Pending project analysis retries: %', remaining;
    END IF;
    RAISE NOTICE 'Project analysis retries are drained.';
END;
$guard$;
