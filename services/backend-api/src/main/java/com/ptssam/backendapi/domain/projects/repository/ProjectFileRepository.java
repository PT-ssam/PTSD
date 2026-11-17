package com.ptssam.backendapi.domain.projects.repository;

import com.ptssam.backendapi.domain.projects.dto.ProjectFileResponse;
import com.ptssam.backendapi.domain.projects.dto.ProjectFileSlot;
import com.ptssam.backendapi.domain.projects.entity.ProjectFileType;
import io.r2dbc.spi.Row;
import lombok.RequiredArgsConstructor;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.stereotype.Repository;
import reactor.core.publisher.Mono;

import java.util.List;
import java.util.Optional;

@Repository
@RequiredArgsConstructor
public class ProjectFileRepository {
    private final DatabaseClient databaseClient;

    public Mono<List<ProjectFileResponse>> findAllOwned(long projectId, long userId) {
        return databaseClient.sql("""
                SELECT f.id, f.file_type::text AS file_type, f.original_name, f.file_size, f.status
                FROM projects p
                JOIN users u ON u.id = p.user_id AND u.deleted_at IS NULL
                LEFT JOIN project_files f ON f.project_id = p.id
                WHERE p.id = :projectId AND p.user_id = :userId AND p.deleted_at IS NULL
                ORDER BY f.file_type, f.id
                """)
                .bind("projectId", projectId)
                .bind("userId", userId)
                .<Optional<ProjectFileResponse>>map((row, metadata) -> {
                    // 프로젝트는 있지만 파일이 없으면 LEFT JOIN이 파일 ID를 null로 반환한다.
                    Long fileId = row.get("id", Long.class);
                    if (fileId == null) {
                        return Optional.empty();
                    }
                    return Optional.of(new ProjectFileResponse(fileId.toString(),
                            ProjectFileType.valueOf(row.get("file_type", String.class)),
                            row.get("original_name", String.class), row.get("file_size", Long.class),
                            row.get("status", String.class)));
                })
                .all()
                .collectList()
                .filter(rows -> !rows.isEmpty())
                .map(rows -> rows.stream().flatMap(Optional::stream).toList());
    }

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
                                         String name, String key, long size, String contentType) {
        // RFP는 내용 해시·형식이 포함된 S3 키로 중복을 식별한다.
        // 나머지 문서는 부분 유니크 인덱스로 종류별 한 개를 보장한다.
        String conflictTarget = type == ProjectFileType.RFP
                ? "(storage_key)"
                : "(project_id, file_type) WHERE file_type <> 'RFP'";
        return databaseClient.sql("""
                INSERT INTO project_files
                    (project_id, file_type, original_name, storage_key, content_type, file_size, status)
                SELECT p.id, CAST(:type AS project_file_type), :name, :key, :contentType,
                    :size, 'UPLOADING'
                FROM projects p
                JOIN users u ON u.id = p.user_id AND u.deleted_at IS NULL
                WHERE p.id = :projectId AND p.user_id = :userId
                  AND p.deleted_at IS NULL AND p.status = 'UPLOADING'
                FOR SHARE OF p, u
                ON CONFLICT %s DO UPDATE
                    SET storage_key = EXCLUDED.storage_key
                    WHERE project_files.storage_key = EXCLUDED.storage_key
                RETURNING id, original_name, storage_key, status
                """.formatted(conflictTarget))
                .bind("projectId", projectId)
                .bind("userId", userId)
                .bind("type", type.name())
                .bind("name", name)
                .bind("key", key)
                .bind("size", size)
                .bind("contentType", contentType)
                .map((row, metadata) -> mapSlot(row))
                .one();
    }

    public Mono<ProjectFileSlot> findPresentation(long projectId) {
        return databaseClient.sql("""
                SELECT id, original_name, storage_key, status
                FROM project_files
                WHERE project_id = :projectId AND file_type = 'PRESENTATION'
                """)
                .bind("projectId", projectId)
                .map((row, metadata) -> mapSlot(row))
                .one();
    }

    public Mono<Boolean> hasSessions(long projectId) {
        return databaseClient.sql("SELECT EXISTS (SELECT 1 FROM sessions WHERE project_id = :projectId)")
                .bind("projectId", projectId)
                .mapValue(Boolean.class)
                .one();
    }

    // 프로젝트 잠금을 획득하고 세션이 없는지 확인한 트랜잭션에서 호출한다.
    public Mono<Boolean> replacePresentation(long projectId, ProjectFileSlot current, String name, String key, long size, String contentType) {
        return databaseClient.sql("""
                UPDATE project_files
                SET original_name = :name, storage_key = :key, file_size = :size, content_type = :contentType,
                    status = 'UPLOADED', updated_at = CURRENT_TIMESTAMP
                WHERE project_id = :projectId AND file_type = 'PRESENTATION'
                  AND id = :fileId AND storage_key = :previousKey
                """)
                .bind("projectId", projectId)
                .bind("fileId", current.id())
                .bind("previousKey", current.storageKey())
                .bind("name", name)
                .bind("key", key)
                .bind("size", size)
                .bind("contentType", contentType)
                .fetch().rowsUpdated().map(count -> count == 1);
    }

    public Mono<Boolean> markUploaded(long fileId, long projectId, long userId, String key) {
        return databaseClient.sql("""
                WITH owned AS MATERIALIZED (
                    SELECT p.id
                    FROM projects p
                    JOIN users u ON u.id = p.user_id AND u.deleted_at IS NULL
                    WHERE p.id = :projectId AND p.user_id = :userId
                      AND p.deleted_at IS NULL AND p.status = 'UPLOADING'
                    FOR SHARE OF p, u
                ), target AS MATERIALIZED (
                    SELECT f.id, f.status
                    FROM project_files f JOIN owned ON f.project_id = owned.id
                    WHERE f.id = :fileId AND f.storage_key = :key
                    FOR NO KEY UPDATE OF f
                ), updated AS (
                    UPDATE project_files f
                    SET status = 'UPLOADED', updated_at = CURRENT_TIMESTAMP
                    FROM target
                    WHERE f.id = target.id AND target.status = 'UPLOADING'
                    RETURNING f.id
                )
                SELECT EXISTS (SELECT 1 FROM updated) FROM target
                """)
                .bind("fileId", fileId)
                .bind("projectId", projectId)
                .bind("userId", userId)
                .bind("key", key)
                .mapValue(Boolean.class)
                .one();
    }

    private static ProjectFileSlot mapSlot(Row row) {
        return new ProjectFileSlot(
                row.get("id", Long.class),
                row.get("original_name", String.class),
                row.get("storage_key", String.class),
                "UPLOADED".equals(row.get("status", String.class)));
    }
}
