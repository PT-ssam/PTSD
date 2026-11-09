package com.ptssam.backendapi.domain.projects.repository;

import com.ptssam.backendapi.domain.projects.dto.ProjectFileSlot;
import com.ptssam.backendapi.domain.projects.entity.ProjectFileType;
import lombok.RequiredArgsConstructor;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.stereotype.Repository;
import reactor.core.publisher.Mono;

@Repository
@RequiredArgsConstructor
public class ProjectFileRepository {
    private final DatabaseClient databaseClient;

    public Mono<String> findOwnedStatus(long projectId, long userId) {
        return databaseClient.sql("""
                SELECT p.status::text
                FROM projects p
                JOIN users u ON u.id = p.user_id AND u.deleted_at IS NULL
                WHERE p.id = :projectId AND p.user_id = :userId AND p.deleted_at IS NULL
                """)
                .bind("projectId", projectId)
                .bind("userId", userId)
                .mapValue(String.class)
                .one();
    }

    public Mono<ProjectFileSlot> reserve(long projectId, long userId, ProjectFileType type,
                                         String name, String key, long size) {
        return databaseClient.sql("""
                INSERT INTO project_files
                    (project_id, file_type, original_name, storage_key, content_type, file_size, status)
                SELECT p.id, CAST(:type AS project_file_type), :name, :key, 'application/pdf',
                    :size, 'UPLOADING'
                FROM projects p
                JOIN users u ON u.id = p.user_id AND u.deleted_at IS NULL
                WHERE p.id = :projectId AND p.user_id = :userId
                  AND p.deleted_at IS NULL AND p.status = 'UPLOADING'
                FOR SHARE OF p, u
                ON CONFLICT (project_id, file_type) DO UPDATE
                    SET storage_key = EXCLUDED.storage_key
                    WHERE project_files.storage_key = EXCLUDED.storage_key
                RETURNING id, original_name, status
                """)
                .bind("projectId", projectId)
                .bind("userId", userId)
                .bind("type", type.name())
                .bind("name", name)
                .bind("key", key)
                .bind("size", size)
                .map((row, metadata) -> new ProjectFileSlot(
                        row.get("id", Long.class),
                        row.get("original_name", String.class),
                        "UPLOADED".equals(row.get("status", String.class))))
                .one();
    }

    public Mono<Boolean> markUploaded(long fileId, long projectId, long userId) {
        return databaseClient.sql("""
                WITH owned AS MATERIALIZED (
                    SELECT p.id
                    FROM projects p
                    JOIN users u ON u.id = p.user_id AND u.deleted_at IS NULL
                    WHERE p.id = :projectId AND p.user_id = :userId
                      AND p.deleted_at IS NULL AND p.status = 'UPLOADING'
                    FOR SHARE OF p, u
                ), updated AS (
                    UPDATE project_files f
                    SET status = 'UPLOADED', updated_at = CURRENT_TIMESTAMP
                    FROM owned
                    WHERE f.id = :fileId AND f.project_id = owned.id AND f.status = 'UPLOADING'
                    RETURNING f.id
                )
                SELECT EXISTS (SELECT 1 FROM updated)
                FROM owned
                WHERE EXISTS (
                    SELECT 1 FROM project_files f WHERE f.id = :fileId AND f.project_id = owned.id
                )
                """)
                .bind("fileId", fileId)
                .bind("projectId", projectId)
                .bind("userId", userId)
                .mapValue(Boolean.class)
                .one();
    }
}
