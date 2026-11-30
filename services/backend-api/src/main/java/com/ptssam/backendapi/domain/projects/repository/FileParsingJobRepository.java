package com.ptssam.backendapi.domain.projects.repository;

import com.ptssam.backendapi.domain.projects.dto.DocumentJobClaim;
import com.ptssam.backendapi.domain.projects.dto.FileParsingDispatch;
import com.ptssam.backendapi.domain.projects.dto.DocumentJobResult;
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
public class FileParsingJobRepository {
    private final DatabaseClient database;

    // 업로드 완료 파일부터 선점한다. 다른 파드가 잠근 작업은 다음 후보로 넘긴다.
    public Flux<FileParsingDispatch> claimDue(int limit, int maxAttempts, Duration lease) {
        return database.sql("""
                WITH due AS (
                    SELECT j.job_id, f.id AS file_id, f.project_id, f.file_type::text AS file_type, f.storage_key
                    FROM project_file_parsing_jobs j
                    JOIN project_files f ON f.id = j.file_id AND f.status = 'UPLOADED' AND f.deleted_at IS NULL
                    JOIN projects p ON p.id = f.project_id AND p.deleted_at IS NULL
                    JOIN users u ON u.id = p.user_id AND u.deleted_at IS NULL
                    WHERE j.status = 'PENDING' AND j.dispatch_attempts < :maxAttempts
                      AND j.next_dispatch_at <= CURRENT_TIMESTAMP
                    ORDER BY j.next_dispatch_at, j.job_id
                    LIMIT :limit FOR UPDATE OF j SKIP LOCKED
                )
                UPDATE project_file_parsing_jobs j
                SET dispatch_attempts = j.dispatch_attempts + 1,
                    next_dispatch_at = CURRENT_TIMESTAMP + :leaseMs * INTERVAL '1 millisecond',
                    updated_at = CURRENT_TIMESTAMP
                FROM due WHERE j.job_id = due.job_id
                RETURNING j.job_id, j.dispatch_attempts, j.next_dispatch_at,
                          due.project_id, due.file_id, due.file_type, due.storage_key, j.doc_json_key
                """).bind("limit", limit).bind("maxAttempts", maxAttempts).bind("leaseMs", lease.toMillis())
                .map((row, metadata) -> new FileParsingDispatch(
                        new DocumentJobClaim(row.get("job_id", UUID.class), row.get("dispatch_attempts", Integer.class),
                                row.get("next_dispatch_at", OffsetDateTime.class)),
                        row.get("project_id", Long.class), row.get("file_id", Long.class),
                        row.get("file_type", String.class), row.get("storage_key", String.class),
                        row.get("doc_json_key", String.class))).all();
    }

    public record ParsingLookup(FileParsingDispatch file, boolean processing) {}

    // 접수가 확인됐거나 전송 횟수를 소진한 작업의 조회 시각을 예약한다. 잠금은 AI HTTP 요청 전에 해제한다.
    public Flux<ParsingLookup> claimResultLookups(int limit, int maxAttempts) {
        return database.sql("""
                WITH due AS (
                    SELECT j.job_id, f.project_id, f.file_type::text AS file_type, f.storage_key
                    FROM project_file_parsing_jobs j
                    JOIN project_files f ON f.id = j.file_id AND f.status = 'UPLOADED' AND f.deleted_at IS NULL
                    JOIN projects p ON p.id = f.project_id AND p.deleted_at IS NULL
                    JOIN users u ON u.id = p.user_id AND u.deleted_at IS NULL
                    WHERE (j.status = 'PROCESSING' OR (j.status = 'PENDING' AND j.dispatch_attempts >= :maxAttempts))
                      AND j.next_dispatch_at <= CURRENT_TIMESTAMP
                      AND j.updated_at <= CURRENT_TIMESTAMP - INTERVAL '2 minutes'
                    ORDER BY j.next_dispatch_at, j.job_id
                    LIMIT :limit FOR UPDATE OF j SKIP LOCKED
                )
                UPDATE project_file_parsing_jobs j
                SET next_dispatch_at = CURRENT_TIMESTAMP + LEAST(INTERVAL '10 minutes',
                        GREATEST(INTERVAL '1 minute', (CURRENT_TIMESTAMP - j.updated_at) / 2))
                FROM due WHERE j.job_id = due.job_id
                RETURNING j.job_id, due.project_id, j.file_id, due.file_type, due.storage_key, j.doc_json_key,
                          j.dispatch_attempts, j.next_dispatch_at, j.status = 'PROCESSING' AS processing
                """).bind("limit", limit).bind("maxAttempts", maxAttempts)
                .map((row, metadata) -> new ParsingLookup(new FileParsingDispatch(
                        new DocumentJobClaim(row.get("job_id", UUID.class), row.get("dispatch_attempts", Integer.class),
                                row.get("next_dispatch_at", OffsetDateTime.class)),
                        row.get("project_id", Long.class), row.get("file_id", Long.class),
                        row.get("file_type", String.class), row.get("storage_key", String.class),
                        row.get("doc_json_key", String.class)),
                        row.get("processing", Boolean.class))).all();
    }

    // 조회를 기다리는 사이 다음 선점이나 콜백이 끝났다면 이전 응답을 무시한다.
    public Mono<Long> finishLookup(DocumentJobClaim claim, DocumentJobResult result) {
        var query = database.sql("""
                UPDATE project_file_parsing_jobs
                SET status = :status, error_code = :code, updated_at = CURRENT_TIMESTAMP
                WHERE job_id = :job AND status IN ('PROCESSING', 'PENDING')
                  AND dispatch_attempts = :attempt AND next_dispatch_at = :deadline
                """).bind("job", claim.jobId()).bind("attempt", claim.attempt())
                .bind("deadline", claim.nextDispatchAt()).bind("status", result.status().name());
        return bindErrorCode(query, result).fetch().rowsUpdated();
    }

    // 선점 이후 도착한 이전 응답이나 종료된 작업은 갱신하지 않는다.
    public Mono<Long> recordAcceptance(DocumentJobClaim claim, boolean accepted) {
        return database.sql("""
                UPDATE project_file_parsing_jobs
                SET status = CASE WHEN :accepted THEN 'PROCESSING' ELSE 'FAILED' END,
                    error_code = CASE WHEN :accepted THEN NULL ELSE 'AI_DISPATCH_REJECTED' END,
                    updated_at = CURRENT_TIMESTAMP
                WHERE job_id = :job AND status = 'PENDING'
                  AND dispatch_attempts = :attempt AND next_dispatch_at = :deadline
                """).bind("accepted", accepted).bind("job", claim.jobId())
                .bind("attempt", claim.attempt()).bind("deadline", claim.nextDispatchAt())
                .fetch().rowsUpdated();
    }

    // 작업 행을 잠그고 상태와 오류 코드가 모두 같은지 확인한다. 작업이 없으면 빈 결과다.
    public Mono<Boolean> lockAndMatchResult(UUID jobId, DocumentJobResult result) {
        var query = database.sql("""
                SELECT status = :status AND error_code IS NOT DISTINCT FROM CAST(:code AS varchar)
                FROM project_file_parsing_jobs WHERE job_id = :job FOR UPDATE
                """).bind("job", jobId).bind("status", result.status().name());
        return bindErrorCode(query, result).mapValue(Boolean.class).one();
    }

    public Mono<Long> finishParsing(UUID jobId, DocumentJobResult result) {
        var query = database.sql("""
                UPDATE project_file_parsing_jobs
                SET status = :status, error_code = :code, updated_at = CURRENT_TIMESTAMP
                WHERE job_id = :job AND (status = 'PROCESSING' OR (status = 'PENDING' AND dispatch_attempts > 0))
                """).bind("job", jobId).bind("status", result.status().name());
        return bindErrorCode(query, result).fetch().rowsUpdated();
    }

    private static DatabaseClient.GenericExecuteSpec bindErrorCode(DatabaseClient.GenericExecuteSpec query,
                                                                    DocumentJobResult result) {
        return result.errorCode() == null ? query.bindNull("code", String.class) : query.bind("code", result.errorCode());
    }

    // 현재 선점의 다음 전송 시각만 바꾼다. 늦게 도착한 이전 시도의 결과는 무시한다.
    public Mono<Long> scheduleRetry(DocumentJobClaim claim, Duration delay) {
        return database.sql("""
                UPDATE project_file_parsing_jobs
                SET next_dispatch_at = CURRENT_TIMESTAMP + :delayMs * INTERVAL '1 millisecond',
                    updated_at = CURRENT_TIMESTAMP
                WHERE job_id = :job AND status = 'PENDING'
                  AND dispatch_attempts = :attempt AND next_dispatch_at = :deadline
                """).bind("delayMs", delay.toMillis()).bind("job", claim.jobId())
                .bind("attempt", claim.attempt()).bind("deadline", claim.nextDispatchAt())
                .fetch().rowsUpdated();
    }
}
