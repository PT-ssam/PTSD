package com.ptssam.backendapi.domain.projects.repository;

import com.ptssam.backendapi.domain.projects.dto.ProjectAnalysisRetryState;
import com.ptssam.backendapi.domain.projects.entity.ProjectStatus;
import lombok.RequiredArgsConstructor;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.stereotype.Repository;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

import java.util.Set;
import java.util.UUID;

@Repository
@RequiredArgsConstructor
public class ProjectAnalysisRetryRepository {
    private final DatabaseClient database;

    // 초안·질문 생성에는 프로젝트에 고정된 제출 스냅샷을 가진 작업만 사용한다.
    static final String FILE_JOB_SNAPSHOT = "j.files->0->>'fileId' IS NOT NULL";

    // 자료를 바꾸면 질문 근거도 바뀌므로 최초 위원 구성이나 회차가 생기기 전까지만 허용한다.
    static final String FILE_REPAIR_SCOPE = """
            p.status = 'FAILED' AND p.initial_persona_set_id IS NULL
            AND j.status = 'FAILED' AND (j.initial_draft_request IS NULL OR j.error_code = 'EXPECTED_QA_FORMAT_INVALID')
            AND NOT EXISTS (SELECT 1 FROM persona_sets ps WHERE ps.project_id = p.id)
            AND NOT EXISTS (SELECT 1 FROM sessions s WHERE s.project_id = p.id)
            """;

    // 적재가 켜진 환경에서만 제출한 파일의 크기 초과를 재시도 제한에 반영한다.
    static final String HAS_OVERSIZED_ARTIFACT = """
            :requireIndex AND EXISTS (
                SELECT 1 FROM jsonb_array_elements(j.files) AS submitted(file)
                JOIN project_files f ON f.id = (file->>'fileId')::bigint
                                    AND f.project_id = j.project_id AND f.deleted_at IS NULL
                JOIN project_file_embedding_jobs e ON e.file_id = f.id
                WHERE e.index_status = 'FAILED' AND e.index_error_code = '%s'
            )
            """.formatted(FileEmbeddingIndexRepository.ARTIFACT_TOO_LARGE);

    public Mono<ProjectAnalysisRetryState> lockOwned(long projectId, long userId) {
        return database.sql("""
                SELECT p.status::text AS project_status, p.analysis_attempt,
                       CASE WHEN %s AND p.initial_persona_set_id IS NULL AND j.status = 'FAILED'
                            THEN j.job_id END AS failed_document,
                       CASE WHEN %s AND p.initial_persona_set_id IS NULL AND j.status = 'SUCCEEDED'
                                 AND pg.error_code IS DISTINCT FROM 'EXPECTED_QA_FORMAT_INVALID'
                            THEN pg.persona_generation_job_id END AS failed_persona
                FROM projects p
                JOIN users u ON u.id = p.user_id AND u.deleted_at IS NULL
                LEFT JOIN project_document_jobs j ON j.project_id = p.id
                LEFT JOIN LATERAL (
                    SELECT min(persona_set_id) AS set_id
                    FROM persona_sets WHERE project_id = p.id HAVING count(*) = 1
                ) s ON true
                LEFT JOIN persona_generation_jobs pg ON pg.persona_set_id = s.set_id AND pg.status = 'FAILED'
                WHERE p.id = :project AND p.user_id = :owner AND p.deleted_at IS NULL
                FOR NO KEY UPDATE OF p FOR SHARE OF u
                """.formatted(FILE_JOB_SNAPSHOT, FILE_JOB_SNAPSHOT))
                .bind("project", projectId).bind("owner", userId)
                .map((row, metadata) -> new ProjectAnalysisRetryState(
                        ProjectStatus.valueOf(row.get("project_status", String.class)),
                        row.get("analysis_attempt", Long.class), row.get("failed_document", UUID.class),
                        row.get("failed_persona", UUID.class)))
                .one();
    }

    // 프로젝트 잠금을 잡은 다음 문장에서 읽어, 기다리는 동안 커밋된 적재 오류까지 확인한다.
    public Mono<String> findDocumentRetryBlocker(UUID jobId, boolean requireIndex) {
        return database.sql("""
                SELECT CASE WHEN j.error_code = 'EXPECTED_QA_FORMAT_INVALID'
                                  OR failure.error_code = 'EXPECTED_QA_FORMAT_INVALID' THEN 'EXPECTED_QA_FORMAT_INVALID'
                            WHEN (%s) THEN '%s' END AS blocker
                FROM project_document_jobs j LEFT JOIN LATERAL (%s) failure ON j.initial_draft_request IS NULL
                WHERE j.job_id = :job
                """.formatted(HAS_OVERSIZED_ARTIFACT, FileEmbeddingIndexRepository.ARTIFACT_TOO_LARGE,
                        DocumentJobRepository.SUBMITTED_FILE_FAILURE))
                .bind("job", jobId).bind("requireIndex", requireIndex)
                .map((row, metadata) -> java.util.Optional.ofNullable(row.get("blocker", String.class)))
                .one().flatMap(Mono::justOrEmpty);
    }

    // 원본 키와 제출 목록은 그대로 둔다. 실패 작업에만 새 ID 또는 적재 예약을 적용한다.
    public Mono<Void> retryFiles(UUID documentJobId, boolean requireIndex) {
        return database.sql("""
                WITH submitted AS (
                    SELECT f.id, f.project_id, f.storage_key
                    FROM project_document_jobs j
                    CROSS JOIN LATERAL jsonb_array_elements(j.files) submitted(file)
                    JOIN project_files f ON f.id = (file->>'fileId')::bigint AND f.project_id = j.project_id
                    WHERE j.job_id = :job AND f.status = 'UPLOADED' AND f.deleted_at IS NULL
                ), reparse AS (
                    SELECT p.file_id, gen_random_uuid() AS next_id, f.project_id, f.storage_key
                    FROM project_file_parsing_jobs p JOIN submitted f ON f.id = p.file_id
                    WHERE p.status = 'FAILED'
                      AND NOT EXISTS (SELECT 1 FROM project_file_embedding_jobs e WHERE e.file_id = p.file_id)
                ), parsing AS (
                    UPDATE project_file_parsing_jobs p
                    SET job_id = r.next_id, status = 'PENDING', dispatch_attempts = 0, error_code = NULL,
                        next_dispatch_at = now(), updated_at = now(),
                        doc_json_key = %s || '/file-jobs/v1/retries/' || r.next_id || '/parsed/doc.json'
                    FROM reparse r WHERE p.file_id = r.file_id AND p.status = 'FAILED' RETURNING p.file_id
                ), embedding_retries AS (
                    SELECT e.file_id, e.status = 'FAILED' OR COALESCE(e.index_error_code IN (
                        'INVALID_EMBEDDING_ARTIFACT', 'UNSUPPORTED_EMBEDDING_ARTIFACT',
                        'LEGACY_EMBEDDING_SOURCE_MISMATCH', 'EMBEDDING_ARTIFACT_NOT_FOUND'
                    ), false) AS regenerate
                    FROM submitted f JOIN project_file_parsing_jobs p ON p.file_id = f.id AND p.status = 'SUCCEEDED'
                    JOIN project_file_embedding_jobs e ON e.file_id = f.id
                    WHERE e.status = 'FAILED' OR (:requireIndex AND e.index_status = 'FAILED'
                        AND e.index_error_code IS DISTINCT FROM '%s')
                )
                UPDATE project_file_embedding_jobs e
                SET job_id = CASE WHEN r.regenerate THEN gen_random_uuid() ELSE e.job_id END,
                    status = CASE WHEN r.regenerate THEN 'PENDING' ELSE e.status END,
                    error_code = NULL, dispatch_attempts = CASE WHEN r.regenerate THEN 0 ELSE e.dispatch_attempts END,
                    next_dispatch_at = CASE WHEN r.regenerate THEN now() ELSE e.next_dispatch_at END,
                    artifact_key = CASE WHEN r.regenerate THEN NULL ELSE e.artifact_key END,
                    index_status = CASE WHEN r.regenerate THEN NULL ELSE 'PENDING' END,
                    index_attempts = 0, index_error_code = NULL,
                    next_index_at = CASE WHEN r.regenerate THEN NULL ELSE now() END
                FROM embedding_retries r WHERE e.file_id = r.file_id
                """.formatted(FileArtifactPaths.directory("r.storage_key", "r.project_id", "r.file_id"),
                        FileEmbeddingIndexRepository.ARTIFACT_TOO_LARGE))
                .bind("job", documentJobId).bind("requireIndex", requireIndex).fetch().rowsUpdated().then();
    }

    // 미전송 작업은 ID를 보존한다. 보냈던 작업은 ID와 전송 본문을 모두 새로 시작한다.
    public Mono<Long> retryDocument(UUID jobId) {
        return database.sql("""
                UPDATE project_document_jobs
                SET job_id = CASE WHEN dispatch_attempts > 0 THEN gen_random_uuid() ELSE job_id END,
                    created_at = CASE WHEN dispatch_attempts > 0
                        THEN GREATEST(clock_timestamp(), created_at + interval '1 microsecond') ELSE created_at END,
                    status = 'PENDING', dispatch_attempts = 0, error_code = NULL,
                    next_dispatch_at = now(), next_reconcile_at = NULL, initial_draft_request = NULL
                WHERE job_id = :job AND status = 'FAILED' AND error_code IS DISTINCT FROM 'EXPECTED_QA_FORMAT_INVALID'
                """).bind("job", jobId).fetch().rowsUpdated();
    }

    // 위원 구성을 보존하고 기존 질문 생성 작업의 실행 번호만 올린다.
    public Mono<Long> retryPersona(UUID jobId) {
        return database.sql("""
                UPDATE persona_generation_jobs
                SET status = 'PENDING', attempt_no = attempt_no + 1, dispatch_attempts = 0,
                    next_dispatch_at = now(), dispatch_rejection_retry_at = NULL,
                    error_code = NULL, completed_at = NULL
                WHERE persona_generation_job_id = :job AND status = 'FAILED' AND error_code IS DISTINCT FROM 'EXPECTED_QA_FORMAT_INVALID'
                """).bind("job", jobId).fetch().rowsUpdated();
    }

    public Mono<Long> startRetry(long projectId, long attempt) {
        return database.sql("""
                UPDATE projects SET status = 'PROCESSING', analysis_attempt = analysis_attempt + 1, updated_at = now()
                WHERE id = :project AND status = 'FAILED' AND analysis_attempt = :attempt
                RETURNING analysis_attempt
                """).bind("project", projectId).bind("attempt", attempt).mapValue(Long.class).one();
    }

    // 프로젝트 잠금 이후 별도 문장에서 현재 제출본에 실패가 확정된 파일만 읽는다.
    public Flux<Long> findRepairFileIds(long projectId, boolean requireIndex) {
        return database.sql("""
                SELECT DISTINCT failure.file_id
                FROM projects p JOIN project_document_jobs j ON j.project_id = p.id
                CROSS JOIN LATERAL (%s) failure
                WHERE p.id = :project AND (%s)
                """.formatted(DocumentJobRepository.SUBMITTED_FILE_FAILURES, FILE_REPAIR_SCOPE))
                .bind("project", projectId).bind("requireIndex", requireIndex)
                .mapValue(Long.class).all();
    }

    // 재요청은 이전 제출본에서 실제로 취소된 파일 명단이 같을 때 확인 응답만 보낸다.
    public Flux<Long> findCanceledSubmissionFileIds(long projectId) {
        return database.sql("""
                SELECT DISTINCT f.id
                FROM project_document_jobs j
                CROSS JOIN LATERAL jsonb_array_elements(j.files) submitted(file)
                JOIN project_files f ON f.id = (file->>'fileId')::bigint AND f.project_id = j.project_id
                WHERE j.project_id = :project AND j.status = 'FAILED' AND f.deleted_at IS NOT NULL
                """).bind("project", projectId).mapValue(Long.class).all();
    }

    public Mono<Long> reopenUploads(long projectId, long attempt) {
        return database.sql("""
                UPDATE projects SET status = 'UPLOADING', analysis_attempt = analysis_attempt + 1, updated_at = now()
                WHERE id = :project AND status = 'FAILED' AND analysis_attempt = :attempt
                RETURNING analysis_attempt
                """).bind("project", projectId).bind("attempt", attempt).mapValue(Long.class).one();
    }
}
