package com.ptssam.backendapi.domain.projects.repository;

import com.ptssam.backendapi.domain.projects.dto.DocumentJobClaim;
import com.ptssam.backendapi.domain.projects.dto.DocumentJobResult;
import lombok.RequiredArgsConstructor;
import org.springframework.http.HttpStatus;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.stereotype.Repository;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

import java.time.Duration;
import java.time.OffsetDateTime;
import java.util.UUID;

@Repository
@RequiredArgsConstructor
public class FileEmbeddingJobRepository {
    private final DatabaseClient database;

    public record EmbeddingDispatch(DocumentJobClaim claim, long projectId, long fileId, boolean processing,
                                    String docJsonKey) {}

    private static final String FILES = """
            project_files f
            JOIN projects p ON p.id = f.project_id AND p.deleted_at IS NULL
            JOIN users u ON u.id = p.user_id AND u.deleted_at IS NULL
            """;
    private static final String ACTIVE_FILE = "f.id = j.file_id AND f.status = 'UPLOADED' AND f.deleted_at IS NULL";
    private static final String DISPATCH_DUE = "j.status = 'PENDING' AND j.dispatch_attempts < :maxAttempts";
    private static final String LOOKUP_DUE = """
            (j.status = 'PROCESSING' OR
             (j.status = 'PENDING' AND j.dispatch_attempts >= :maxAttempts))
            """;
    private static final String STARTED = """
            (j.status = 'PROCESSING' OR
             (j.status = 'PENDING' AND j.dispatch_attempts > 0))
            """;
    private static final String RESULT = "status = :status, error_code = :code";
    private static final String FENCE = """
            AND j.dispatch_attempts = :attempt AND j.next_dispatch_at = :deadline
            """;

    // 휴지통에서도 파싱 결과를 받으면 작업을 기록한다. 선점은 복구된 프로젝트에서만 가능하다.
    public Mono<Void> enqueueForParsingJob(UUID parsingJobId) {
        return database.sql("""
                INSERT INTO project_file_embedding_jobs (file_id)
                SELECT j.file_id
                FROM project_file_parsing_jobs j
                JOIN project_files f ON %s
                JOIN projects p ON p.id = f.project_id
                JOIN users u ON u.id = p.user_id AND u.deleted_at IS NULL
                WHERE j.job_id = :job AND j.status = 'SUCCEEDED'
                ON CONFLICT (file_id) DO NOTHING
                """.formatted(ACTIVE_FILE))
                .bind("job", parsingJobId).fetch().rowsUpdated().then();
    }

    public Flux<EmbeddingDispatch> claimDue(int limit, int maxAttempts, Duration lease) {
        return claim(limit, maxAttempts, lease, DISPATCH_DUE, "dispatch_attempts = j.dispatch_attempts + 1,");
    }

    public Flux<EmbeddingDispatch> claimResultLookups(int limit, int maxAttempts, Duration lease) {
        return claim(limit, maxAttempts, lease, LOOKUP_DUE, "");
    }

    private Flux<EmbeddingDispatch> claim(int limit, int maxAttempts, Duration lease, String due, String increment) {
        if (limit < 1 || maxAttempts < 1 || lease.toMillis() < 1) {
            return Flux.error(new IllegalArgumentException("임베딩 선점 제한과 예약 기간은 양수여야 합니다."));
        }
        return database.sql("""
                WITH due AS (
                    SELECT j.job_id, f.project_id,
                           %s AS doc_json_key
                    FROM project_file_embedding_jobs j JOIN project_file_parsing_jobs parsing USING (file_id), %s
                    WHERE %s AND %s AND j.next_dispatch_at <= CURRENT_TIMESTAMP
                    ORDER BY j.next_dispatch_at, j.job_id
                    -- 파일 취소는 파일을 잠근 뒤 작업을 삭제한다. 선점은 작업 행만 잠근다.
                    LIMIT :limit FOR UPDATE OF j SKIP LOCKED
                )
                UPDATE project_file_embedding_jobs j
                SET %s next_dispatch_at = CURRENT_TIMESTAMP + :leaseMs * INTERVAL '1 millisecond'
                FROM due WHERE j.job_id = due.job_id
                RETURNING j.job_id, j.dispatch_attempts, j.next_dispatch_at,
                          due.project_id, j.file_id, j.status = 'PROCESSING' AS processing, due.doc_json_key
                """.formatted(FileArtifactPaths.documentKey("parsing.doc_json_key", "f.storage_key"),
                        FILES, ACTIVE_FILE, due, increment))
                .bind("limit", limit).bind("maxAttempts", maxAttempts).bind("leaseMs", lease.toMillis())
                .map((row, metadata) -> new EmbeddingDispatch(
                        new DocumentJobClaim(row.get("job_id", UUID.class),
                                row.get("dispatch_attempts", Integer.class),
                                row.get("next_dispatch_at", OffsetDateTime.class)),
                        row.get("project_id", Long.class), row.get("file_id", Long.class), row.get("processing", Boolean.class),
                        row.get("doc_json_key", String.class)))
                .all();
    }

    private DatabaseClient.GenericExecuteSpec update(UUID jobId, String assignments, String condition) {
        return database.sql("""
                UPDATE project_file_embedding_jobs j SET %s
                FROM %s WHERE %s AND j.job_id = :job AND %s
                """.formatted(assignments, FILES, ACTIVE_FILE, condition)).bind("job", jobId);
    }

    private DatabaseClient.GenericExecuteSpec fenced(DocumentJobClaim claim, String assignments, String condition) {
        return update(claim.jobId(), assignments, condition + " " + FENCE)
                .bind("attempt", claim.attempt()).bind("deadline", claim.nextDispatchAt());
    }

    public Mono<Long> recordAcceptance(DocumentJobClaim claim, boolean accepted) {
        String outcome = accepted ? "status = 'PROCESSING'" :
                "status = 'FAILED', error_code = 'AI_DISPATCH_REJECTED'";
        return fenced(claim, outcome, "j.status = 'PENDING'").fetch().rowsUpdated();
    }

    public Mono<Long> scheduleRetry(DocumentJobClaim claim, Duration delay) {
        return fenced(claim, "next_dispatch_at = CURRENT_TIMESTAMP + :delayMs * INTERVAL '1 millisecond'",
                "j.status = 'PENDING'").bind("delayMs", delay.toMillis()).fetch().rowsUpdated();
    }

    public record FinishedEmbedding(UUID jobId, long fileId, long projectId) {}

    // UPDATE가 실제로 첫 종료 전이를 수행한 경우에만 DB에서 확인한 식별자를 반환한다.
    public Mono<FinishedEmbedding> finishResult(UUID jobId, DocumentJobResult result, EmbeddingDispatch lookup) {
        String condition = STARTED;
        if (lookup != null) {
            condition += " " + FENCE + " AND j.file_id = :file AND f.project_id = :project";
        }
        var write = update(jobId, RESULT, condition + " RETURNING j.job_id, j.file_id, f.project_id");
        if (lookup != null) {
            write = write.bind("attempt", lookup.claim().attempt()).bind("deadline", lookup.claim().nextDispatchAt())
                    .bind("file", lookup.fileId()).bind("project", lookup.projectId());
        }
        var finished = bindResult(write, result).map((row, metadata) -> new FinishedEmbedding(
                row.get("job_id", UUID.class), row.get("file_id", Long.class), row.get("project_id", Long.class))).one();
        if (lookup != null) return finished;
        return finished.switchIfEmpty(Mono.defer(() -> verifyCallback(jobId, result).then(Mono.empty())));
    }

    private Mono<Void> verifyCallback(UUID jobId, DocumentJobResult result) {
        var current = database.sql("""
                SELECT j.status = :status AND j.error_code IS NOT DISTINCT FROM CAST(:code AS varchar) AS matches
                FROM project_file_embedding_jobs j, %s
                WHERE %s AND j.job_id = :job FOR UPDATE OF j
                """.formatted(FILES, ACTIVE_FILE)).bind("job", jobId);
        return bindResult(current, result).mapValue(Boolean.class).one()
                .switchIfEmpty(Mono.error(new ResponseStatusException(HttpStatus.NOT_FOUND, "파일 임베딩 작업을 찾을 수 없습니다.")))
                .filter(Boolean.TRUE::equals)
                .switchIfEmpty(Mono.error(new ResponseStatusException(HttpStatus.CONFLICT, "파일 임베딩 결과가 일치하지 않습니다.")))
                .then();
    }

    private static DatabaseClient.GenericExecuteSpec bindResult(DatabaseClient.GenericExecuteSpec query, DocumentJobResult result) {
        query = query.bind("status", result.status().name());
        return result.errorCode() == null ? query.bindNull("code", String.class) : query.bind("code", result.errorCode());
    }

}
