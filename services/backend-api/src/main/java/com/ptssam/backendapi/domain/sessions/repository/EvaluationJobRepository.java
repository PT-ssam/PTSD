package com.ptssam.backendapi.domain.sessions.repository;

import com.ptssam.backendapi.domain.sessions.dto.EvaluationJobClaim;
import com.ptssam.backendapi.domain.sessions.entity.SessionMode;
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
                .map((row, metadata) -> new EvaluationJobClaim(row.get("job_id", UUID.class),
                        row.get("session_id", Long.class), row.get("project_id", Long.class),
                        SessionMode.valueOf(row.get("mode", String.class)), row.get("attempt_no", Integer.class),
                        row.get("dispatch_attempts", Integer.class), row.get("next_dispatch_at", OffsetDateTime.class)))
                .all();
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

    // 첫 요청이 명시적으로 거절된 경우 작업과 회차를 함께 실패 처리한다.
    public Mono<Long> reject(EvaluationJobClaim claim) {
        return bindClaim(database.sql("""
                WITH failed AS (
                    UPDATE evaluation_jobs
                    SET status = 'FAILED', error_code = 'AI_DISPATCH_REJECTED', completed_at = statement_timestamp()
                    WHERE job_id = :jobId AND status = 'PENDING' AND attempt_no = :attemptNo
                      AND dispatch_attempts = :dispatchAttempts AND next_dispatch_at = :leaseUntil
                    RETURNING session_id
                )
                UPDATE sessions s SET status = 'EVALUATION_FAILED'
                FROM failed WHERE s.id = failed.session_id AND s.status = 'EVALUATING'
                """), claim).fetch().rowsUpdated();
    }

    private static DatabaseClient.GenericExecuteSpec bindClaim(DatabaseClient.GenericExecuteSpec spec,
                                                                EvaluationJobClaim claim) {
        return spec.bind("jobId", claim.jobId()).bind("attemptNo", claim.attemptNo())
                .bind("dispatchAttempts", claim.dispatchAttempts()).bind("leaseUntil", claim.leaseUntil());
    }
}
