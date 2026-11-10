package com.ptssam.backendapi.domain.projects.repository;

import com.ptssam.backendapi.domain.projects.dto.DocumentJobDispatch;
import com.ptssam.backendapi.domain.projects.dto.DocumentJobResult;
import com.ptssam.backendapi.domain.projects.entity.DocumentJobStatus;
import com.ptssam.backendapi.domain.projects.entity.ProjectStatus;
import lombok.RequiredArgsConstructor;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.stereotype.Repository;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

import java.time.Duration;
import java.util.UUID;

@Repository
@RequiredArgsConstructor
public class DocumentJobRepository {

    private final DatabaseClient database;

    // 한 번에 선점하고 시도 번호와 다음 처리 가능 시각을 기록한다.
    public Flux<DocumentJobDispatch> claimDispatches(int limit, int maxAttempts, Duration lease, Duration grace) {
        return database.sql("""
                WITH due AS (
                    SELECT j.job_id
                    FROM project_document_jobs j
                    JOIN projects p ON p.id = j.project_id AND p.deleted_at IS NULL AND p.status = 'PROCESSING'
                    JOIN users u ON u.id = p.user_id AND u.deleted_at IS NULL
                    WHERE j.status = 'PENDING' AND j.dispatch_attempts < :maxAttempts
                      AND j.next_dispatch_at <= CURRENT_TIMESTAMP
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
                RETURNING j.job_id, j.project_id, j.dispatch_attempts, j.files::text AS files_json
                """)
                .bind("limit", limit).bind("maxAttempts", maxAttempts)
                .bind("leaseMs", lease.toMillis()).bind("graceMs", grace.toMillis())
                .map((row, metadata) -> new DocumentJobDispatch(
                        row.get("job_id", UUID.class), row.get("project_id", Long.class),
                        row.get("dispatch_attempts", Integer.class), row.get("files_json", String.class)))
                .all();
    }

    public Mono<Void> markDispatched(DocumentJobDispatch job, Duration reconcileInterval) {
        return database.sql("""
                UPDATE project_document_jobs
                SET status = 'DISPATCHED',
                    next_reconcile_at = CURRENT_TIMESTAMP + interval '1 millisecond' * :delayMs
                WHERE job_id = :jobId AND status = 'PENDING' AND dispatch_attempts = :attempt
                """)
                .bind("jobId", job.jobId()).bind("attempt", job.attempt())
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
                    WHERE j.status = 'DISPATCHED'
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

    public Mono<Void> scheduleDispatchRetry(DocumentJobDispatch job, Duration delay) {
        return database.sql("""
                UPDATE project_document_jobs
                SET next_dispatch_at = CURRENT_TIMESTAMP + interval '1 millisecond' * :delayMs
                WHERE job_id = :jobId AND status = 'PENDING' AND dispatch_attempts = :attempt
                """)
                .bind("jobId", job.jobId()).bind("attempt", job.attempt()).bind("delayMs", delay.toMillis())
                .fetch().rowsUpdated().then();
    }

    public Flux<UUID> findExhaustedDispatches(int maxAttempts, int limit) {
        return database.sql("""
                SELECT j.job_id
                FROM project_document_jobs j
                JOIN projects p ON p.id = j.project_id AND p.deleted_at IS NULL AND p.status = 'PROCESSING'
                JOIN users u ON u.id = p.user_id AND u.deleted_at IS NULL
                WHERE j.status = 'PENDING' AND j.dispatch_attempts = :maxAttempts
                  AND j.next_dispatch_at <= CURRENT_TIMESTAMP
                ORDER BY j.next_dispatch_at, j.job_id
                LIMIT :limit
                """)
                .bind("maxAttempts", maxAttempts).bind("limit", limit).mapValue(UUID.class).all();
    }

    public Mono<Boolean> failDispatch(UUID jobId, int attempt, String errorCode, boolean onlyIfDue) {
        return database.sql("""
                UPDATE project_document_jobs SET status = 'FAILED', error_code = :errorCode
                WHERE job_id = :jobId AND status = 'PENDING' AND dispatch_attempts = :attempt
                  AND (NOT :onlyIfDue OR next_dispatch_at <= CURRENT_TIMESTAMP)
                """)
                .bind("jobId", jobId).bind("attempt", attempt)
                .bind("errorCode", errorCode).bind("onlyIfDue", onlyIfDue)
                .fetch().rowsUpdated().map(count -> count == 1);
    }

    public Mono<Long> lockProjectForJob(UUID jobId) {
        // /complete와 같은 순서로 프로젝트를 먼저 잠가 교차 잠금을 피한다.
        return database.sql("""
                SELECT p.id
                FROM project_document_jobs j
                JOIN projects p ON p.id = j.project_id AND p.deleted_at IS NULL
                JOIN users u ON u.id = p.user_id AND u.deleted_at IS NULL
                WHERE j.job_id = :jobId
                FOR NO KEY UPDATE OF p FOR SHARE OF u
                """)
                .bind("jobId", jobId).mapValue(Long.class).one();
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

    public Mono<Boolean> finishProject(long projectId, ProjectStatus status) {
        return database.sql("""
                UPDATE projects SET status = CAST(:status AS project_status), updated_at = CURRENT_TIMESTAMP
                WHERE id = :projectId AND status = 'PROCESSING'
                """)
                .bind("projectId", projectId)
                .bind("status", status.name())
                .fetch().rowsUpdated().map(count -> count == 1);
    }
}
