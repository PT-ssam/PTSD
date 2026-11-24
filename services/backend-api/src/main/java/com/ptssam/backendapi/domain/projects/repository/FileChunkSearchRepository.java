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
    public Mono<FileChunkSearchResult> search(long projectId, UUID jobId, Long sessionId,
                                             Long[] fileIds, String model, String vector, int topK) {
        var query = database.sql("""
                WITH submitted_scope AS (
                    SELECT p.id, j.files
                    FROM projects p
                    JOIN users u ON u.id = p.user_id AND u.deleted_at IS NULL
                    JOIN project_document_jobs j ON j.project_id = p.id
                    WHERE p.id = :projectId AND p.deleted_at IS NULL AND j.files->0->>'fileId' IS NOT NULL
                      AND (
                          (j.job_id = :jobId AND j.initial_draft_request IS NOT NULL
                              AND j.status IN ('PENDING', 'DISPATCHED'))
                          OR EXISTS (
                              SELECT 1 FROM sessions s
                              WHERE s.id = :sessionId AND s.project_id = p.id AND s.user_id = p.user_id
                                AND s.status = 'IN_PROGRESS'
                          )
                      )
                ), selected_files AS (
                    SELECT f.id, f.file_type, e.job_id, e.embedding_model,
                           e.index_status = 'SUCCEEDED' AS indexed,
                           (parsing.status = 'FAILED' OR e.status = 'FAILED' OR e.index_status = 'FAILED') AS failed
                    FROM submitted_scope p
                    CROSS JOIN LATERAL jsonb_array_elements(p.files) submitted
                    JOIN project_files f ON f.id = CAST(submitted->>'fileId' AS bigint)
                        AND f.project_id = p.id AND f.deleted_at IS NULL
                    LEFT JOIN project_file_parsing_jobs parsing ON parsing.file_id = f.id
                    LEFT JOIN project_file_embedding_jobs e ON e.file_id = f.id
                    WHERE :allFiles OR f.id = ANY(:fileIds)
                ), scope AS (
                    SELECT COUNT(*) AS files,
                           COUNT(*) FILTER (WHERE indexed AND embedding_model = :model) AS ready,
                           COUNT(*) FILTER (WHERE failed) AS failed,
                           COUNT(*) FILTER (WHERE indexed AND embedding_model <> :model) AS mismatched
                    FROM selected_files
                ), best AS (
                    SELECT c.id, c.chunk_key, f.id AS file_id, f.file_type, c.chunk_text, c.section_path, c.source_refs,
                           c.embedding OPERATOR(public.<=>) CAST(:vector AS public.vector) AS distance
                    FROM selected_files f
                    JOIN project_file_chunks c ON c.embedding_job_id = f.job_id
                    CROSS JOIN scope s
                    WHERE s.files > 0 AND s.files = s.ready AND s.failed = 0
                      AND (:allFiles OR s.files = :requestedCount)
                      AND public.vector_norm(c.embedding) > 0
                    ORDER BY distance, c.id
                    LIMIT :topK
                )
                SELECT EXISTS (SELECT 1 FROM submitted_scope) AS scope_found,
                       s.files, s.ready, s.failed, s.mismatched,
                       CAST(COALESCE((SELECT jsonb_agg(jsonb_build_object(
                           'chunkId', chunk_key, 'fileId', CAST(file_id AS text), 'fileType', file_type,
                           'text', chunk_text, 'sectionPath', section_path, 'sourceRefs', source_refs,
                           'score', 1 - distance
                       ) ORDER BY distance, id) FROM best), '[]'::jsonb) AS text) AS chunks
                FROM scope s
                """)
                .bind("projectId", projectId)
                .bind("allFiles", fileIds.length == 0)
                .bind("fileIds", fileIds)
                .bind("requestedCount", fileIds.length)
                .bind("model", model)
                .bind("vector", vector)
                .bind("topK", topK);
        query = jobId == null ? query.bindNull("jobId", UUID.class) : query.bind("jobId", jobId);
        query = sessionId == null ? query.bindNull("sessionId", Long.class) : query.bind("sessionId", sessionId);
        return query.map((row, metadata) -> new FileChunkSearchResult(
                        row.get("scope_found", Boolean.class), row.get("files", Long.class),
                        row.get("ready", Long.class), row.get("failed", Long.class),
                        row.get("mismatched", Long.class), row.get("chunks", String.class)))
                .one();
    }
}
