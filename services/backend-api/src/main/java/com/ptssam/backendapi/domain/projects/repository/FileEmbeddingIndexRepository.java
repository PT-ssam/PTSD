package com.ptssam.backendapi.domain.projects.repository;

import com.ptssam.backendapi.domain.projects.dto.FileEmbeddingIndexClaim;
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
public class FileEmbeddingIndexRepository {
    public static final String ARTIFACT_TOO_LARGE = "EMBEDDING_ARTIFACT_TOO_LARGE";

    private final DatabaseClient database;

    private static final String EMBEDDING_KEY = "COALESCE("
            + "regexp_replace(parsing.doc_json_key, '/parsed/doc[.]json$', ''), "
            + FileArtifactPaths.directory("f.storage_key", "f.project_id", "f.id")
            + " || '/file-jobs/v1') || '/embeddings/' || j.job_id || '.json'";

    public Mono<Void> enqueue(UUID jobId, long fileId, long projectId) {
        return database.sql("""
                UPDATE project_file_embedding_jobs j
                SET artifact_key = %s, index_status = 'PENDING', next_index_at = CURRENT_TIMESTAMP
                FROM project_files f JOIN project_file_parsing_jobs parsing ON parsing.file_id = f.id
                WHERE j.job_id = :job AND j.status = 'SUCCEEDED' AND j.index_status IS NULL
                  AND j.file_id = f.id AND f.id = :file AND f.project_id = :project
                """.formatted(EMBEDDING_KEY)).bind("job", jobId).bind("file", fileId).bind("project", projectId)
                .fetch().rowsUpdated().then();
    }

    // 새 적재를 먼저 처리한다. 이전 임베딩 성공 건은 활성 상태인 프로젝트의 제출 파일만 이관한다.
    public Flux<FileEmbeddingIndexClaim> claimDue(int limit, Duration lease) {
        return database.sql("""
                WITH due AS (
                    SELECT j.job_id, f.project_id, f.content_sha256, %s AS inferred_artifact_key
                    FROM project_file_embedding_jobs j
                    JOIN project_files f ON f.id = j.file_id
                    JOIN project_file_parsing_jobs parsing ON parsing.file_id = f.id
                    JOIN projects p ON p.id = f.project_id
                    JOIN users u ON u.id = p.user_id
                    WHERE f.deleted_at IS NULL AND f.status = 'UPLOADED'
                      AND p.deleted_at IS NULL AND u.deleted_at IS NULL
                      AND (
                          (j.index_status = 'PENDING' AND j.next_index_at <= CURRENT_TIMESTAMP)
                          OR (j.status = 'SUCCEEDED' AND j.index_status IS NULL AND EXISTS (
                              SELECT 1
                              FROM project_document_jobs d
                              CROSS JOIN LATERAL jsonb_array_elements(d.files) AS submitted
                              WHERE d.project_id = p.id AND submitted->>'fileId' = CAST(f.id AS text)
                          ))
                      )
                    ORDER BY j.next_index_at NULLS LAST, j.job_id
                    LIMIT :limit FOR UPDATE OF j SKIP LOCKED
                )
                UPDATE project_file_embedding_jobs j
                SET index_status = 'PENDING',
                    artifact_key = COALESCE(j.artifact_key, due.inferred_artifact_key),
                    next_index_at = CURRENT_TIMESTAMP + :leaseMs * INTERVAL '1 millisecond'
                FROM due WHERE j.job_id = due.job_id
                RETURNING j.job_id, j.artifact_key, due.project_id, j.file_id, due.content_sha256,
                          j.index_attempts, j.next_index_at
                """.formatted(EMBEDDING_KEY)).bind("limit", limit).bind("leaseMs", lease.toMillis())
                .map((row, metadata) -> new FileEmbeddingIndexClaim(
                        row.get("job_id", UUID.class), row.get("artifact_key", String.class),
                        row.get("project_id", Long.class), row.get("file_id", Long.class),
                        row.get("content_sha256", String.class), row.get("index_attempts", Integer.class),
                        row.get("next_index_at", OffsetDateTime.class)))
                .all();
    }

    // 선점이 유실된 응답은 반영하지 않는다. 이 갱신과 청크 INSERT는 한 트랜잭션에서 커밋한다.
    public Mono<Long> markIndexed(FileEmbeddingIndexClaim claim, String model) {
        return fenced(claim, """
                index_status = 'SUCCEEDED', index_attempts = index_attempts + 1, embedding_model = :model,
                index_error_code = NULL, indexed_at = CURRENT_TIMESTAMP, next_index_at = NULL
                """).bind("model", model).fetch().rowsUpdated();
    }

    public Mono<Long> recordFailure(FileEmbeddingIndexClaim claim, String errorCode, Duration retryDelay,
                                    boolean retry) {
        // 크기 초과 확정은 수동 재시도와 같은 프로젝트 행 잠금으로 직렬화한다.
        boolean lockProject = !retry && ARTIFACT_TOO_LARGE.equals(errorCode);
        return fenced(claim, """
                index_status = CASE WHEN :retry THEN 'PENDING' ELSE 'FAILED' END,
                index_attempts = index_attempts + 1,
                index_error_code = CASE WHEN :retry THEN NULL ELSE :error END,
                next_index_at = CASE WHEN :retry
                    THEN CURRENT_TIMESTAMP + :delayMs * INTERVAL '1 millisecond' ELSE NULL END
                """, lockProject).bind("retry", retry).bind("error", errorCode).bind("delayMs", retryDelay.toMillis())
                .fetch().rowsUpdated();
    }

    private DatabaseClient.GenericExecuteSpec fenced(FileEmbeddingIndexClaim claim, String assignments) {
        return fenced(claim, assignments, false);
    }

    private DatabaseClient.GenericExecuteSpec fenced(FileEmbeddingIndexClaim claim, String assignments,
                                                       boolean lockProject) {
        String update = """
                UPDATE project_file_embedding_jobs SET %s
                WHERE job_id = :job AND index_status = 'PENDING'
                  AND index_attempts = :attempts AND next_index_at = :leaseUntil
                """.formatted(assignments);
        var query = lockProject ? database.sql("""
                WITH locked_project AS MATERIALIZED (
                    SELECT id FROM projects WHERE id = :project FOR NO KEY UPDATE
                )
                """ + update + " AND EXISTS (SELECT 1 FROM locked_project)").bind("project", claim.projectId())
                : database.sql(update);
        return query.bind("job", claim.jobId())
                .bind("attempts", claim.completedAttempts()).bind("leaseUntil", claim.leaseUntil());
    }

    public Mono<Void> insertChunks(UUID jobId, int start, String chunks) {
        return database.sql("""
                INSERT INTO project_file_chunks
                    (embedding_job_id, chunk_key, chunk_order, chunk_text, section_path, source_refs, embedding)
                SELECT :job, chunk->>'chunkId', :start + CAST(ordinality AS integer) - 1,
                       chunk->>'text', chunk->'sectionPath', chunk->'sourceRefs',
                       CAST(CAST(chunk->'vector' AS text) AS public.vector)
                FROM jsonb_array_elements(CAST(:chunks AS jsonb)) WITH ORDINALITY AS entries(chunk, ordinality)
                """).bind("job", jobId).bind("start", start).bind("chunks", chunks).fetch().rowsUpdated().then();
    }
}
