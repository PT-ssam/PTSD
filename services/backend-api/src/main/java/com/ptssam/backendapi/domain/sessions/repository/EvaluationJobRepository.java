package com.ptssam.backendapi.domain.sessions.repository;

import com.ptssam.backendapi.domain.notifications.NotificationService;
import org.springframework.transaction.annotation.Transactional;
import com.ptssam.backendapi.domain.sessions.dto.EvaluationJobClaim;
import com.ptssam.backendapi.domain.sessions.dto.EvaluationJobResult;
import com.ptssam.backendapi.domain.sessions.dto.EvaluationJobState;
import com.ptssam.backendapi.domain.sessions.entity.SessionMode;
import io.r2dbc.spi.Row;
import lombok.RequiredArgsConstructor;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.stereotype.Repository;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

import java.time.Duration;
import java.time.OffsetDateTime;
import java.util.UUID;

@Repository
@RequiredArgsConstructor
public class EvaluationJobRepository {
    private final DatabaseClient database;
    private final NotificationService notifications;

    // 먼저 선점하고 DB 잠금을 해제한 뒤 AI에 HTTP 요청을 보낸다.
    public Flux<EvaluationJobClaim> claimDue(int limit, int maxDispatchAttempts, Duration lease) {
        return database.sql("""
                WITH due AS (
                    SELECT j.job_id, s.project_id, s.mode::text AS mode
                    FROM evaluation_jobs j
                    JOIN sessions s ON s.id = j.session_id AND s.status = 'EVALUATING'
                    WHERE j.status = 'PENDING' AND j.dispatch_attempts < :maxDispatchAttempts
                      AND j.next_dispatch_at <= statement_timestamp()
                    ORDER BY j.next_dispatch_at, j.job_id
                    LIMIT :limit FOR UPDATE OF j SKIP LOCKED
                )
                UPDATE evaluation_jobs j
                SET dispatch_attempts = j.dispatch_attempts + 1,
                    next_dispatch_at = statement_timestamp() + :leaseMs * interval '1 millisecond'
                FROM due WHERE j.job_id = due.job_id
                RETURNING j.job_id, j.session_id, due.project_id, due.mode, j.attempt_no,
                          j.dispatch_attempts, j.next_dispatch_at
                """).bind("limit", limit).bind("maxDispatchAttempts", maxDispatchAttempts)
                .bind("leaseMs", lease.toMillis())
                .map((row, metadata) -> mapClaim(row)).all();
    }

    // 접수됐거나 POST 재시도를 소진한 행만 가져오고 다음 조회 시간을 선점한다.
    public Flux<EvaluationJobClaim> claimLookups(int limit, int maxDispatchAttempts,
                                                 Duration activeDelay, Duration uncertainDelay) {
        return database.sql("""
                WITH due AS (
                    SELECT j.job_id, s.project_id, s.mode::text AS mode
                    FROM evaluation_jobs j
                    JOIN sessions s ON s.id = j.session_id AND s.status = 'EVALUATING'
                    WHERE j.next_dispatch_at <= statement_timestamp()
                      AND (j.status = 'DISPATCHED' OR (j.status = 'PENDING' AND j.dispatch_attempts >= :maxDispatchAttempts))
                    ORDER BY j.next_dispatch_at, j.job_id
                    LIMIT :limit FOR UPDATE OF j SKIP LOCKED
                )
                UPDATE evaluation_jobs j
                SET next_dispatch_at = statement_timestamp()
                    + CASE WHEN j.status = 'DISPATCHED' THEN :activeMs ELSE :uncertainMs END * interval '1 millisecond'
                FROM due WHERE j.job_id = due.job_id
                RETURNING j.job_id, j.session_id, due.project_id, due.mode, j.attempt_no,
                          j.dispatch_attempts, j.next_dispatch_at
                """).bind("limit", limit).bind("maxDispatchAttempts", maxDispatchAttempts)
                .bind("activeMs", activeDelay.toMillis()).bind("uncertainMs", uncertainDelay.toMillis())
                .map((row, metadata) -> mapClaim(row)).all();
    }

    private static EvaluationJobClaim mapClaim(Row row) {
        return new EvaluationJobClaim(row.get("job_id", UUID.class),
                row.get("session_id", Long.class), row.get("project_id", Long.class),
                SessionMode.valueOf(row.get("mode", String.class)), row.get("attempt_no", Integer.class),
                row.get("dispatch_attempts", Integer.class), row.get("next_dispatch_at", OffsetDateTime.class));
    }

    public Mono<Void> markFound(EvaluationJobClaim claim, OffsetDateTime heartbeatAt, Integer percent) {
        var sql = bindClaim(database.sql("""
                UPDATE evaluation_jobs SET status = 'DISPATCHED',
                    last_heartbeat_at = GREATEST(last_heartbeat_at, :heartbeatAt),
                    progress_attempt_no = CASE WHEN :percent IS NULL THEN progress_attempt_no ELSE attempt_no END,
                    progress_percent = CASE WHEN :percent IS NULL THEN progress_percent
                        ELSE GREATEST(CASE WHEN progress_attempt_no = attempt_no THEN progress_percent END, :percent) END
                WHERE job_id = :jobId AND status IN ('PENDING', 'DISPATCHED') AND attempt_no = :attemptNo
                  AND dispatch_attempts = :dispatchAttempts AND next_dispatch_at = :leaseUntil
                """), claim);
        sql = heartbeatAt == null ? sql.bindNull("heartbeatAt", OffsetDateTime.class) : sql.bind("heartbeatAt", heartbeatAt);
        sql = percent == null ? sql.bindNull("percent", Integer.class) : sql.bind("percent", percent);
        return sql.fetch().rowsUpdated().then();
    }

    // 작업을 이미 콜백으로 종결했거나 조회 선점이 바뀌었으면 재전송 예약도 거절한다.
    public Mono<Integer> reserveResend(EvaluationJobClaim claim) {
        return bindClaim(database.sql("""
                UPDATE evaluation_jobs SET dispatch_attempts = dispatch_attempts + 1
                WHERE job_id = :jobId AND status IN ('PENDING', 'DISPATCHED') AND attempt_no = :attemptNo
                  AND dispatch_attempts = :dispatchAttempts AND next_dispatch_at = :leaseUntil
                RETURNING dispatch_attempts
                """), claim).mapValue(Integer.class).one();
    }

    public Mono<Long> accept(EvaluationJobClaim claim, Duration lookupDelay) {
        return bindClaim(database.sql("""
                UPDATE evaluation_jobs
                SET status = 'DISPATCHED',
                    next_dispatch_at = statement_timestamp() + :delayMs * interval '1 millisecond'
                WHERE job_id = :jobId AND status = 'PENDING' AND attempt_no = :attemptNo
                  AND dispatch_attempts = :dispatchAttempts AND next_dispatch_at = :leaseUntil
                """), claim).bind("delayMs", lookupDelay.toMillis()).fetch().rowsUpdated();
    }

    public Mono<Long> scheduleRetry(EvaluationJobClaim claim, Duration delay) {
        return bindClaim(database.sql("""
                UPDATE evaluation_jobs
                SET next_dispatch_at = statement_timestamp() + :delayMs * interval '1 millisecond'
                WHERE job_id = :jobId AND status = 'PENDING' AND attempt_no = :attemptNo
                  AND dispatch_attempts = :dispatchAttempts AND next_dispatch_at = :leaseUntil
                """), claim).bind("delayMs", delay.toMillis()).fetch().rowsUpdated();
    }

    // 현재 선점에서 확인한 전송 거절 또는 시도 충돌을 작업과 회차에 함께 남긴다.
    @Transactional
    public Mono<Long> reject(EvaluationJobClaim claim, String errorCode) {
        return bindClaim(database.sql("""
                WITH failed AS (
                    UPDATE evaluation_jobs
                    SET status = 'FAILED', error_code = :errorCode, completed_at = statement_timestamp()
                    WHERE job_id = :jobId AND status IN ('PENDING', 'DISPATCHED') AND attempt_no = :attemptNo
                      AND dispatch_attempts = :dispatchAttempts AND next_dispatch_at = :leaseUntil
                    RETURNING session_id
                )
                UPDATE sessions s SET status = 'EVALUATION_FAILED'
                FROM failed, projects p WHERE s.id = failed.session_id AND s.status = 'EVALUATING' AND p.id = s.project_id
                RETURNING p.user_id, p.id AS project_id, s.id AS session_id
                """), claim).bind("errorCode", errorCode)
                .map((row, metadata) -> new EvaluationRecipient(row.get("user_id", Long.class),
                        row.get("project_id", Long.class), row.get("session_id", Long.class))).one()
                .flatMap(recipient -> recordResult(recipient.userId(), recipient.projectId(), recipient.sessionId(),
                        claim.jobId(), claim.attemptNo(), false).thenReturn(1L)).defaultIfEmpty(0L);
    }

    private record EvaluationRecipient(long userId, long projectId, long sessionId) {}

    public Mono<Void> recordResult(long userId, long projectId, long sessionId, UUID jobId, int attempt, boolean succeeded) {
        String type = succeeded ? "SESSION_REPORT_READY" : "SESSION_REPORT_FAILED";
        return notifications.record(userId, type, projectId, sessionId, null,
                "evaluation:" + jobId + ":" + attempt + ":" + type);
    }

    // 같은 작업의 콜백과 결과 복구는 작업 행을 먼저 잠가 순서대로 반영한다.
    public Mono<EvaluationJobState> lockResult(UUID jobId) {
        return database.sql("""
                SELECT j.session_id, s.project_id, p.user_id, j.attempt_no, j.dispatch_attempts, j.status::text AS job_status,
                       s.status::text AS session_status, j.error_code, j.next_dispatch_at
                FROM evaluation_jobs j JOIN sessions s ON s.id = j.session_id
                JOIN projects p ON p.id = s.project_id
                WHERE j.job_id = :jobId FOR UPDATE OF j
                """).bind("jobId", jobId).map((row, metadata) -> new EvaluationJobState(
                        row.get("session_id", Long.class), row.get("project_id", Long.class), row.get("user_id", Long.class),
                        row.get("attempt_no", Integer.class), row.get("dispatch_attempts", Integer.class), row.get("job_status", String.class),
                        row.get("session_status", String.class), row.get("error_code", String.class),
                        row.get("next_dispatch_at", OffsetDateTime.class))).one();
    }

    public Mono<Boolean> matchesReport(long sessionId, EvaluationJobResult result) {
        return database.sql("""
                SELECT report_version = :version AND report = CAST(:report AS jsonb)
                FROM session_reports WHERE session_id = :sessionId
                """).bind("sessionId", sessionId).bind("version", result.reportVersion())
                .bind("report", result.report().toString()).mapValue(Boolean.class).one().defaultIfEmpty(false);
    }

    public Mono<Void> saveReport(long sessionId, EvaluationJobResult result) {
        return database.sql("""
                INSERT INTO session_reports (session_id, report_version, report)
                VALUES (:sessionId, :version, CAST(:report AS jsonb))
                """).bind("sessionId", sessionId).bind("version", result.reportVersion())
                .bind("report", result.report().toString()).fetch().rowsUpdated().then();
    }

    public Mono<Long> finish(UUID jobId, EvaluationJobResult result) {
        var sql = database.sql("""
                WITH finalized AS (
                    UPDATE evaluation_jobs
                    SET status = CAST(:jobStatus AS evaluation_job_status), error_code = :errorCode,
                        completed_at = statement_timestamp()
                    WHERE job_id = :jobId AND attempt_no = :attemptNo AND dispatch_attempts > 0
                      AND status IN ('PENDING', 'DISPATCHED')
                    RETURNING session_id
                )
                UPDATE sessions s SET status = CAST(:sessionStatus AS session_status)
                FROM finalized WHERE s.id = finalized.session_id AND s.status = 'EVALUATING'
                """).bind("jobStatus", result.status())
                .bind("sessionStatus", result.succeeded() ? "EVALUATED" : "EVALUATION_FAILED")
                .bind("jobId", jobId).bind("attemptNo", result.attemptNo());
        sql = result.errorCode() == null ? sql.bindNull("errorCode", String.class) : sql.bind("errorCode", result.errorCode());
        return sql.fetch().rowsUpdated();
    }

    public Mono<Void> deleteCheckpoint(long sessionId) {
        return database.sql("DELETE FROM session_checkpoints WHERE session_id = :sessionId")
                .bind("sessionId", sessionId).fetch().rowsUpdated().then();
    }

    private static DatabaseClient.GenericExecuteSpec bindClaim(DatabaseClient.GenericExecuteSpec spec,
                                                                EvaluationJobClaim claim) {
        return spec.bind("jobId", claim.jobId()).bind("attemptNo", claim.attemptNo())
                .bind("dispatchAttempts", claim.dispatchAttempts()).bind("leaseUntil", claim.leaseUntil());
    }
}
