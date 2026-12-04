package com.ptssam.backendapi.domain.projects.repository;

import com.ptssam.backendapi.domain.projects.dto.ProjectAnalysisNotification;
import com.ptssam.backendapi.domain.projects.dto.DocumentJobClaim;
import com.ptssam.backendapi.domain.projects.dto.DocumentJobDispatch;
import com.ptssam.backendapi.domain.projects.dto.DocumentJobResult;
import com.ptssam.backendapi.domain.projects.dto.InitialDraftFile;
import com.ptssam.backendapi.domain.projects.dto.InitialDraftOptionRow;
import com.ptssam.backendapi.domain.projects.entity.DocumentJobStatus;
import com.ptssam.backendapi.domain.projects.entity.ProjectStatus;
import lombok.RequiredArgsConstructor;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.stereotype.Repository;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

import com.ptssam.backendapi.domain.projects.dto.InitialDraftLookup;
import java.time.Duration;
import java.time.OffsetDateTime;
import java.util.UUID;

@Repository
@RequiredArgsConstructor
public class DocumentJobRepository {

    private final DatabaseClient database;

    // 한 번에 선점하고 시도 번호와 다음 처리 가능 시각을 기록한다.
    public Flux<DocumentJobDispatch> claimDispatches(int limit, int maxAttempts, Duration lease, Duration grace) {
        return claimDispatches(limit, maxAttempts, lease, grace, "j.files->0->>'fileId' IS NULL");
    }

    // 최초 전송은 제출 파일 전부의 임베딩을 기다린다. 청크 적재를 쓰는 환경에서는 적재 완료도 확인한다.
    // 접수 응답이 유실된 작업은 저장한 본문으로 재시도한다.
    public Flux<DocumentJobDispatch> claimInitialDrafts(int limit, int maxAttempts, Duration lease, Duration grace,
                                                       boolean requireIndex) {
        String indexCondition = requireIndex ? "AND e.index_status = 'SUCCEEDED'" : "";
        return claimDispatches(limit, maxAttempts, lease, grace, """
                j.files->0->>'fileId' IS NOT NULL AND (
                    j.initial_draft_request IS NOT NULL OR NOT EXISTS (
                        SELECT 1 FROM jsonb_array_elements(j.files) submitted
                        WHERE NOT EXISTS (
                            SELECT 1 FROM project_file_embedding_jobs e
                            WHERE e.file_id = (submitted->>'fileId')::bigint AND e.status = 'SUCCEEDED'
                              %s
                        )
                    )
                )
                """.formatted(indexCondition));
    }

    static final String FILE_FAILURE_STAGES = """
            (VALUES
                (1, 'FILE_PARSING', parsing.status = 'FAILED', parsing.error_code, 'DOCUMENT_PARSE_FAILED'),
                (2, 'FILE_EMBEDDING', embedding.status = 'FAILED', embedding.error_code, 'DOCUMENT_EMBEDDING_FAILED'),
                (3, 'FILE_INDEXING', (:requireIndex OR j.error_code = 'DOCUMENT_INDEX_FAILED')
                     AND embedding.index_status = 'FAILED', embedding.index_error_code, 'DOCUMENT_INDEX_FAILED'),
                (4, 'FILE_PARSING', j.error_code = 'EXPECTED_QA_FORMAT_INVALID' AND pf.file_type = 'EXPECTED_QA'
                     AND parsing.status IS DISTINCT FROM 'FAILED', 'EXPECTED_QA_FORMAT_INVALID', 'DOCUMENT_PARSE_FAILED')
            ) failed(priority, stage, active, code, generic_code)
            """;

    // Use the same failed submitted job for project failure propagation and detail attribution.
    static final String SUBMITTED_FILE_FAILURES = """
            SELECT pf.id AS file_id, failed.stage,
                   CASE WHEN failed.code = 'EXPECTED_QA_FORMAT_INVALID' THEN failed.code
                        ELSE failed.generic_code END AS error_code
            FROM jsonb_array_elements(j.files) WITH ORDINALITY AS submitted(file, ordinal)
            JOIN project_files pf ON pf.id = (file->>'fileId')::bigint AND pf.project_id = j.project_id
                AND pf.deleted_at IS NULL
            LEFT JOIN project_file_parsing_jobs parsing ON parsing.file_id = pf.id
            LEFT JOIN project_file_embedding_jobs embedding ON embedding.file_id = pf.id
            CROSS JOIN LATERAL %s
            WHERE failed.active
            ORDER BY (failed.code IS NOT DISTINCT FROM 'EXPECTED_QA_FORMAT_INVALID') DESC,
                     submitted.ordinal, failed.priority
            """.formatted(FILE_FAILURE_STAGES);

    static final String SUBMITTED_FILE_FAILURE = SUBMITTED_FILE_FAILURES + "LIMIT 1";

    // 제출 파일이 최종 실패하면 최초 초안 작업과 프로젝트를 함께 실패로 표시한다.
    // 제출 전에 끝난 파일 작업도 검사하며, 프로젝트 행부터 잠근다.
    public Flux<ProjectAnalysisNotification> failPendingDraftsWithFailedFiles(int limit, boolean requireIndex) {
        return database.sql("""
                WITH blocked AS (
                    SELECT j.job_id, failure.error_code FROM project_document_jobs j
                    JOIN projects p ON p.id = j.project_id AND p.status = 'PROCESSING' AND p.deleted_at IS NULL
                    JOIN users u ON u.id = p.user_id AND u.deleted_at IS NULL
                    CROSS JOIN LATERAL (
                        %s
                    ) failure
                    WHERE j.status = 'PENDING' AND j.initial_draft_request IS NULL
                      AND j.files->0->>'fileId' IS NOT NULL
                    ORDER BY j.job_id LIMIT :limit FOR NO KEY UPDATE OF p SKIP LOCKED
                ), failed AS (
                    UPDATE project_document_jobs j SET status = 'FAILED', error_code = blocked.error_code
                    FROM blocked
                    WHERE j.job_id = blocked.job_id AND j.status = 'PENDING' AND j.initial_draft_request IS NULL
                    RETURNING j.project_id
                )
                UPDATE projects p SET status = 'FAILED', updated_at = CURRENT_TIMESTAMP
                FROM failed WHERE p.id = failed.project_id AND p.status = 'PROCESSING'
                RETURNING p.user_id, p.id, p.analysis_attempt
                """.formatted(SUBMITTED_FILE_FAILURE)).bind("limit", limit).bind("requireIndex", requireIndex)
                .map((row, metadata) -> ProjectAnalysisNotification.from(row)).all();
    }

    private Flux<DocumentJobDispatch> claimDispatches(int limit, int maxAttempts, Duration lease,
                                                       Duration grace, String eligibility) {
        return database.sql("""
                WITH due AS (
                    SELECT j.job_id, p.analysis_attempt
                    FROM project_document_jobs j
                    JOIN projects p ON p.id = j.project_id AND p.deleted_at IS NULL AND p.status = 'PROCESSING'
                    JOIN users u ON u.id = p.user_id AND u.deleted_at IS NULL
                    WHERE j.status = 'PENDING' AND j.dispatch_attempts < :maxAttempts
                      AND (%s) AND j.next_dispatch_at <= CURRENT_TIMESTAMP
                    ORDER BY j.next_dispatch_at, j.job_id
                    LIMIT :limit
                    FOR UPDATE OF j SKIP LOCKED
                )
                UPDATE project_document_jobs j
                SET dispatch_attempts = j.dispatch_attempts + 1,
                    next_dispatch_at = CURRENT_TIMESTAMP + interval '1 millisecond' *
                        CASE WHEN j.dispatch_attempts + 1 = :maxAttempts THEN :graceMs ELSE :leaseMs END
                FROM due
                WHERE j.job_id = due.job_id
                RETURNING j.job_id, j.project_id, j.dispatch_attempts, j.next_dispatch_at,
                          j.files::text AS files_json, j.created_at, due.analysis_attempt
                """.formatted(eligibility))
                .bind("limit", limit).bind("maxAttempts", maxAttempts)
                .bind("leaseMs", lease.toMillis()).bind("graceMs", grace.toMillis())
                .map((row, metadata) -> new DocumentJobDispatch(
                        mapClaim(row), row.get("project_id", Long.class), row.get("files_json", String.class),
                        row.get("created_at", OffsetDateTime.class), row.get("analysis_attempt", Long.class)))
                .all();
    }

    public Mono<String> findDraftRequest(UUID jobId) {
        return database.sql("""
                SELECT initial_draft_request::text FROM project_document_jobs
                WHERE job_id = :job AND initial_draft_request IS NOT NULL
                """).bind("job", jobId).mapValue(String.class).one();
    }

    // 최초 요청에 넣을 파일과 임베딩 작업 ID를 제출 순서대로 읽는다.
    public Flux<InitialDraftFile> findDraftFiles(UUID jobId) {
        return database.sql("""
                SELECT f->>'fileId' AS file_id, f->>'fileType' AS file_type, e.job_id,
                       %s AS doc_json_key
                FROM project_document_jobs j
                CROSS JOIN LATERAL jsonb_array_elements(j.files) WITH ORDINALITY submitted(f, ord)
                JOIN project_file_embedding_jobs e ON e.file_id = (f->>'fileId')::bigint
                JOIN project_file_parsing_jobs parsing ON parsing.file_id = e.file_id
                WHERE j.job_id = :job ORDER BY ord
                """.formatted(FileArtifactPaths.documentKey("parsing.doc_json_key", "f->>'storageKey'"))).bind("job", jobId)
                .map((row, metadata) -> new InitialDraftFile(row.get("file_id", String.class),
                        row.get("file_type", String.class), row.get("job_id", UUID.class),
                        row.get("doc_json_key", String.class))).all();
    }

    // 공통 활성 선택지와 이 프로젝트의 활성 세부분야를 함께 읽는다.
    public Flux<InitialDraftOptionRow> findDraftOptions(long projectId) {
        return database.sql("""
                SELECT 'requiredFields' AS kind, persona_field_id AS id, name, NULL::bigint AS field_id
                FROM persona_fields WHERE is_active AND required_for_initial
                UNION ALL SELECT 'positions', persona_position_id, name, NULL FROM persona_positions WHERE is_active
                UNION ALL SELECT 'genders', persona_gender_id, name, NULL FROM persona_genders WHERE is_active
                UNION ALL SELECT 'affinities', persona_affinity_id, name, NULL FROM persona_affinities WHERE is_active
                UNION ALL SELECT 'specialties', project_persona_specialty_id, name, persona_field_id
                FROM project_persona_specialties WHERE is_active AND project_id = :project
                ORDER BY kind, id
                """).bind("project", projectId)
                .map((row, metadata) -> {
                    Long field = row.get("field_id", Long.class);
                    return new InitialDraftOptionRow(row.get("kind", String.class), row.get("id", Long.class).toString(),
                            row.get("name", String.class), field == null ? null : field.toString());
                }).all();
    }

    public Mono<String> saveDraftRequest(UUID jobId, String body) {
        // 첫 요청도 재전송과 동일한 PostgreSQL JSONB 문자열을 사용한다.
        return database.sql("""
                UPDATE project_document_jobs SET initial_draft_request = CAST(:body AS jsonb)
                WHERE job_id = :job AND initial_draft_request IS NULL
                RETURNING initial_draft_request::text
                """).bind("job", jobId).bind("body", body).mapValue(String.class).one();
    }

    public Mono<Void> markDispatched(DocumentJobClaim claim, Duration reconcileInterval) {
        return database.sql("""
                UPDATE project_document_jobs
                SET status = 'DISPATCHED',
                    next_reconcile_at = CURRENT_TIMESTAMP + interval '1 millisecond' * :delayMs
                WHERE job_id = :jobId AND status = 'PENDING' AND dispatch_attempts = :attempt
                  AND next_dispatch_at = :claimDeadline
                """)
                .bind("jobId", claim.jobId()).bind("attempt", claim.attempt())
                .bind("claimDeadline", claim.nextDispatchAt())
                .bind("delayMs", reconcileInterval.toMillis()).fetch().rowsUpdated().then();
    }

    // 구버전 파드가 등록한 DISPATCHED 작업은 조회 시각이 null이어도 가져온다.
    public Flux<UUID> claimReconciliations(int limit, Duration interval) {
        return database.sql("""
                WITH due AS (
                    SELECT j.job_id
                    FROM project_document_jobs j
                    JOIN projects p ON p.id = j.project_id AND p.deleted_at IS NULL AND p.status = 'PROCESSING'
                    JOIN users u ON u.id = p.user_id AND u.deleted_at IS NULL
                    WHERE j.status = 'DISPATCHED' AND j.files->0->>'fileId' IS NULL
                      AND (j.next_reconcile_at IS NULL OR j.next_reconcile_at <= CURRENT_TIMESTAMP)
                    ORDER BY j.next_reconcile_at NULLS FIRST, j.job_id
                    LIMIT :limit
                    FOR UPDATE OF j SKIP LOCKED
                )
                UPDATE project_document_jobs j
                SET next_reconcile_at = CURRENT_TIMESTAMP + interval '1 millisecond' * :delayMs
                FROM due
                WHERE j.job_id = due.job_id
                RETURNING j.job_id
                """)
                .bind("limit", limit).bind("delayMs", interval.toMillis())
                .mapValue(UUID.class).all();
    }

    // 접수된 초안과 마지막 POST 응답이 유실된 초안 모두 같은 AI 작업 ID로 조회한다.
    public Flux<InitialDraftLookup> claimDraftLookups(int limit, int maxAttempts, Duration interval) {
        return database.sql("""
                WITH due AS (
                    SELECT j.job_id FROM project_document_jobs j
                    JOIN projects p ON p.id=j.project_id AND p.deleted_at IS NULL
                    JOIN users u ON u.id=p.user_id AND u.deleted_at IS NULL
                    WHERE j.initial_draft_request IS NOT NULL AND (
                        (p.status='PROCESSING' AND (
                            (j.status='DISPATCHED' AND COALESCE(j.next_reconcile_at, now()) <= now())
                            OR (j.status='PENDING' AND j.dispatch_attempts >= :attempts AND j.next_dispatch_at <= now())
                        )) OR (p.status='FAILED' AND j.status='FAILED' AND j.error_code='AI_JOB_LOST'
                               AND j.next_reconcile_at <= now())
                    )
                    ORDER BY (j.status='FAILED'),
                             CASE WHEN j.status='PENDING' THEN j.next_dispatch_at ELSE j.next_reconcile_at END NULLS FIRST,
                             j.job_id LIMIT :limit FOR UPDATE OF j SKIP LOCKED
                )
                UPDATE project_document_jobs j SET next_reconcile_at = now() + :ms * interval '1 millisecond',
                    next_dispatch_at = CASE WHEN j.status='PENDING' THEN now() + :ms * interval '1 millisecond'
                                            ELSE j.next_dispatch_at END
                FROM due WHERE j.job_id=due.job_id RETURNING j.job_id, j.project_id
                """).bind("limit", limit).bind("attempts", maxAttempts).bind("ms", interval.toMillis())
                .map((row, meta) -> new InitialDraftLookup(row.get("job_id", UUID.class),
                        row.get("project_id", Long.class))).all();
    }

    // 호출자가 프로젝트를 잠근 뒤 조회한다. 구버전 작업은 기존 등록 경로를 유지한다.
    public Mono<UUID> findDraftJob(long projectId) {
        return database.sql("""
                SELECT job_id FROM project_document_jobs WHERE project_id=:project AND files->0->>'fileId' IS NOT NULL
                """).bind("project", projectId).mapValue(UUID.class).one();
    }

    public Mono<Void> confirmDraftAccepted(UUID jobId) {
        return database.sql("""
                UPDATE project_document_jobs SET status='DISPATCHED' WHERE job_id=:job
                AND initial_draft_request IS NOT NULL AND status='PENDING' AND dispatch_attempts > 0
                """).bind("job", jobId).then();
    }

    public Mono<Void> scheduleDispatchRetry(DocumentJobClaim claim, Duration delay) {
        return database.sql("""
                UPDATE project_document_jobs
                SET next_dispatch_at = CURRENT_TIMESTAMP + interval '1 millisecond' * :delayMs
                WHERE job_id = :jobId AND status = 'PENDING' AND dispatch_attempts = :attempt
                  AND next_dispatch_at = :claimDeadline
                """)
                .bind("jobId", claim.jobId()).bind("attempt", claim.attempt())
                .bind("claimDeadline", claim.nextDispatchAt()).bind("delayMs", delay.toMillis())
                .fetch().rowsUpdated().then();
    }

    // 전송 횟수를 소진한 작업의 다음 GET 시각을 선점 트랜잭션에서 예약한다.
    public Flux<DocumentJobClaim> claimUnconfirmedDispatches(int maxAttempts, int limit, Duration interval) {
        return database.sql("""
                WITH due AS (
                    SELECT j.job_id
                    FROM project_document_jobs j
                    JOIN projects p ON p.id = j.project_id AND p.deleted_at IS NULL AND p.status = 'PROCESSING'
                    JOIN users u ON u.id = p.user_id AND u.deleted_at IS NULL
                    WHERE j.status = 'PENDING' AND j.files->0->>'fileId' IS NULL AND j.dispatch_attempts >= :maxAttempts
                      AND j.next_dispatch_at <= CURRENT_TIMESTAMP
                    ORDER BY j.next_dispatch_at, j.job_id
                    LIMIT :limit
                    FOR UPDATE OF j SKIP LOCKED
                )
                UPDATE project_document_jobs j
                SET next_dispatch_at = CURRENT_TIMESTAMP + interval '1 millisecond' * :delayMs
                FROM due
                WHERE j.job_id = due.job_id
                RETURNING j.job_id, j.dispatch_attempts, j.next_dispatch_at
                """)
                .bind("maxAttempts", maxAttempts).bind("limit", limit).bind("delayMs", interval.toMillis())
                .map((row, metadata) -> mapClaim(row)).all();
    }

    public Mono<Boolean> failDispatch(DocumentJobClaim claim, String errorCode) {
        return database.sql("""
                UPDATE project_document_jobs SET status = 'FAILED', error_code = :errorCode
                WHERE job_id = :jobId AND status = 'PENDING' AND dispatch_attempts = :attempt
                  AND next_dispatch_at = :claimDeadline
                """)
                .bind("jobId", claim.jobId()).bind("attempt", claim.attempt())
                .bind("claimDeadline", claim.nextDispatchAt()).bind("errorCode", errorCode)
                .fetch().rowsUpdated().map(count -> count == 1);
    }

    public Mono<Long> lockProjectForJob(UUID jobId) {
        return lockProjectForJob(jobId, false);
    }

    public Mono<Long> lockProjectForLegacyResult(UUID jobId) {
        return lockProjectForJob(jobId, true);
    }

    private Mono<Long> lockProjectForJob(UUID jobId, boolean legacyOnly) {
        // 구버전 결과 콜백이 초안 작업을 READY로 바꾸지 못하게 한다.
        return database.sql("""
                SELECT p.id
                FROM project_document_jobs j
                JOIN projects p ON p.id = j.project_id AND p.deleted_at IS NULL
                JOIN users u ON u.id = p.user_id AND u.deleted_at IS NULL
                WHERE j.job_id = :jobId AND (NOT :legacy OR j.files->0->>'fileId' IS NULL)
                  AND (:legacy OR p.status <> 'UPLOADING')
                FOR NO KEY UPDATE OF p FOR SHARE OF u
                """)
                .bind("jobId", jobId).bind("legacy", legacyOnly).mapValue(Long.class).one();
    }

    public Mono<Boolean> finishJob(UUID jobId, DocumentJobResult result) {
        var update = database.sql("""
                UPDATE project_document_jobs
                SET status = :status, error_code = :errorCode, next_reconcile_at = NULL
                WHERE job_id = :jobId
                  AND (status = 'DISPATCHED' OR (status = 'PENDING' AND dispatch_attempts > 0))
                """)
                .bind("jobId", jobId)
                .bind("status", result.status().name());
        update = result.errorCode() == null ? update.bindNull("errorCode", String.class)
                : update.bind("errorCode", result.errorCode());
        return update.fetch().rowsUpdated().map(count -> count == 1);
    }

    public Mono<DocumentJobResult> findResult(UUID jobId) {
        return database.sql("SELECT status, error_code FROM project_document_jobs WHERE job_id = :jobId")
                .bind("jobId", jobId)
                .map((row, metadata) -> new DocumentJobResult(
                        DocumentJobStatus.valueOf(row.get("status", String.class)), row.get("error_code", String.class)))
                .one();
    }

    // 호출자가 프로젝트를 먼저 잠근다. true는 조회상 미접수였던 작업에 실제 결과를 반영했음을 뜻한다.
    public Mono<Boolean> finishDraftJob(UUID jobId, DocumentJobResult result) {
        var update = database.sql("""
                WITH current_job AS (
                    SELECT job_id, status='FAILED' AS recovered FROM project_document_jobs
                    WHERE job_id=:job AND (
                        status='DISPATCHED' OR (status='PENDING' AND dispatch_attempts > 0)
                        OR (status='FAILED' AND error_code='AI_JOB_LOST' AND NOT :missing)
                    )
                    FOR UPDATE
                )
                UPDATE project_document_jobs j
                SET status=:status, error_code=:error,
                    next_reconcile_at=CASE WHEN :missing THEN j.next_reconcile_at END
                FROM current_job c WHERE j.job_id=c.job_id
                RETURNING c.recovered
                """).bind("job", jobId).bind("status", result.status().name())
                .bind("missing", "AI_JOB_LOST".equals(result.errorCode()));
        update = result.errorCode() == null ? update.bindNull("error", String.class) : update.bind("error", result.errorCode());
        return update.mapValue(Boolean.class).one();
    }

    public Mono<ProjectAnalysisNotification> changeProjectStatus(long projectId, ProjectStatus from, ProjectStatus to) {
        return database.sql("""
                UPDATE projects SET status = CAST(:status AS project_status), updated_at = CURRENT_TIMESTAMP
                WHERE id = :projectId AND status = CAST(:from AS project_status)
                RETURNING user_id, id, analysis_attempt
                """)
                .bind("projectId", projectId)
                .bind("from", from.name()).bind("status", to.name())
                .map((row, metadata) -> ProjectAnalysisNotification.from(row)).one();
    }

    private static DocumentJobClaim mapClaim(io.r2dbc.spi.Row row) {
        return new DocumentJobClaim(row.get("job_id", UUID.class), row.get("dispatch_attempts", Integer.class),
                row.get("next_dispatch_at", OffsetDateTime.class));
    }
}
