package com.ptssam.backendapi.domain.projects.repository;

import com.ptssam.backendapi.domain.projects.dto.FileChunkSearchResult;
import lombok.RequiredArgsConstructor;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.stereotype.Repository;
import reactor.core.publisher.Mono;

import java.util.UUID;

@Repository
@RequiredArgsConstructor
public class FileChunkSearchRepository {
    private final DatabaseClient database;

    // 요청 범위의 준비 상태와 검색 결과를 같은 PostgreSQL 스냅샷에서 읽는다.
    public Mono<FileChunkSearchResult> search(long projectId, UUID jobId, Long attemptNo, Long sessionId,
                                             Long[] fileIds, String model, String vector, int topK, Long afterChunkId) {
        var query = database.sql("""
                WITH submitted_scope AS (
                    SELECT p.id, j.files
                    FROM projects p
                    JOIN users u ON u.id = p.user_id AND u.deleted_at IS NULL
                    JOIN project_document_jobs j ON j.project_id = p.id
                    WHERE p.id = :projectId AND p.deleted_at IS NULL AND j.files->0->>'fileId' IS NOT NULL
                      AND (
                          (:attemptNo IS NULL AND j.job_id = :jobId AND j.initial_draft_request IS NOT NULL
                              AND j.status IN ('PENDING', 'DISPATCHED'))
                          OR (j.status = 'SUCCEEDED' AND EXISTS (
                              SELECT 1 FROM persona_generation_jobs g
                              JOIN persona_sets ps USING (persona_set_id)
                              WHERE g.persona_generation_job_id = :jobId AND ps.project_id = p.id
                                AND g.attempt_no = :attemptNo AND g.dispatch_attempts > 0
                                AND g.status IN ('PENDING', 'DISPATCHED')
                          ))
                          OR EXISTS (
                              SELECT 1 FROM sessions s
                              WHERE s.id = :sessionId AND s.project_id = p.id AND s.user_id = p.user_id
                                AND (s.status = 'IN_PROGRESS' OR (s.status = 'EVALUATING' AND EXISTS (
                                    SELECT 1 FROM evaluation_jobs e
                                    WHERE e.session_id = s.id AND e.dispatch_attempts > 0
                                      AND e.status IN ('PENDING', 'DISPATCHED')
                                )))
                          )
                      )
                ), selected_files AS (
                    SELECT f.id, f.file_type, e.job_id, e.embedding_model,
                           e.index_status = 'SUCCEEDED' AS indexed,
                           CASE
                               WHEN parsing.status = 'FAILED'
                                   THEN COALESCE(NULLIF(BTRIM(parsing.error_code), ''), 'DOCUMENT_PARSE_FAILED')
                               WHEN e.status = 'FAILED' THEN e.error_code
                               WHEN e.index_status = 'FAILED' THEN e.index_error_code
                           END AS error_code
                    FROM submitted_scope p
                    CROSS JOIN LATERAL jsonb_array_elements(p.files) submitted
                    JOIN project_files f ON f.id = CAST(submitted->>'fileId' AS bigint)
                        AND f.project_id = p.id AND f.deleted_at IS NULL
                    LEFT JOIN project_file_parsing_jobs parsing ON parsing.file_id = f.id
                    LEFT JOIN project_file_embedding_jobs e ON e.file_id = f.id
                    WHERE :allFiles OR f.id = ANY(:fileIds)
                ), scope AS (
                    SELECT COUNT(*) AS files,
                           COUNT(*) FILTER (WHERE error_code IS NULL AND indexed
                               AND (:afterChunkId IS NOT NULL OR embedding_model = :model)) AS ready,
                           COUNT(error_code) AS failed,
                           COUNT(*) FILTER (WHERE error_code IS NULL AND indexed
                               AND :afterChunkId IS NULL AND embedding_model <> :model) AS mismatched,
                           CAST(COALESCE(jsonb_agg(jsonb_build_object(
                               'fileId', CAST(id AS text), 'errorCode', error_code
                           ) ORDER BY id) FILTER (WHERE error_code IS NOT NULL), '[]'::jsonb) AS text) AS file_errors
                    FROM selected_files
                ), best AS (
                    SELECT c.id, c.chunk_key, c.chunk_order, f.id AS file_id, f.file_type, c.chunk_text,
                           c.section_path, c.source_refs,
                           CASE WHEN :afterChunkId IS NULL
                               THEN c.embedding OPERATOR(public.<=>) CAST(:vector AS public.vector)
                           END AS distance
                    FROM selected_files f
                    JOIN project_file_chunks c ON c.embedding_job_id = f.job_id
                    CROSS JOIN scope s
                    WHERE (s.files = s.ready OR s.failed > 0)
                      AND f.error_code IS NULL AND f.indexed
                      AND (:afterChunkId IS NOT NULL OR f.embedding_model = :model)
                      AND (:allFiles OR s.files = :requestedCount)
                      AND CASE WHEN :afterChunkId IS NULL THEN public.vector_norm(c.embedding) > 0
                               ELSE c.id > :afterChunkId END
                    ORDER BY distance, c.id
                    LIMIT :topK
                )
                SELECT EXISTS (SELECT 1 FROM submitted_scope) AS scope_found,
                       s.files, s.ready, s.failed, s.mismatched, s.file_errors,
                       CAST(COALESCE((SELECT jsonb_agg(jsonb_build_object(
                           'chunkId', chunk_key, 'fileId', CAST(file_id AS text), 'fileType', file_type,
                           'text', chunk_text, 'sectionPath', section_path, 'sourceRefs', source_refs
                       ) || CASE WHEN :afterChunkId IS NULL THEN jsonb_build_object('score', 1 - distance)
                                ELSE jsonb_build_object('chunkOrder', chunk_order)
                            END ORDER BY distance, id) FROM best), '[]'::jsonb) AS text) AS chunks,
                       (SELECT MAX(id) FROM best HAVING :afterChunkId IS NOT NULL AND COUNT(*) = :topK) AS next_chunk_id
                FROM scope s
                """)
                .bind("projectId", projectId)
                .bind("allFiles", fileIds.length == 0)
                .bind("fileIds", fileIds)
                .bind("requestedCount", fileIds.length)
                .bind("topK", topK);
        query = afterChunkId == null ? query.bindNull("afterChunkId", Long.class) : query.bind("afterChunkId", afterChunkId);
        query = model == null ? query.bindNull("model", String.class) : query.bind("model", model);
        query = vector == null ? query.bindNull("vector", String.class) : query.bind("vector", vector);
        query = jobId == null ? query.bindNull("jobId", UUID.class) : query.bind("jobId", jobId);
        query = attemptNo == null ? query.bindNull("attemptNo", Long.class) : query.bind("attemptNo", attemptNo);
        query = sessionId == null ? query.bindNull("sessionId", Long.class) : query.bind("sessionId", sessionId);
        return query.map((row, metadata) -> new FileChunkSearchResult(
                        row.get("scope_found", Boolean.class), row.get("files", Long.class),
                        row.get("ready", Long.class), row.get("failed", Long.class),
                        row.get("mismatched", Long.class), row.get("chunks", String.class),
                        row.get("file_errors", String.class), row.get("next_chunk_id", Long.class)))
                .one();
    }
}
