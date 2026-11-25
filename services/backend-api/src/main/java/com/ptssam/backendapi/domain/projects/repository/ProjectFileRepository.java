package com.ptssam.backendapi.domain.projects.repository;

import com.ptssam.backendapi.domain.projects.dto.InspectedFile;
import com.ptssam.backendapi.domain.projects.dto.ProjectFileListItem;
import com.ptssam.backendapi.domain.projects.dto.ReservedProjectFile;
import com.ptssam.backendapi.domain.projects.entity.ProjectFileType;
import io.r2dbc.spi.Row;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.stereotype.Repository;
import reactor.core.publisher.Mono;

import java.util.List;
import java.util.Optional;

@Repository
public class ProjectFileRepository {
    private final DatabaseClient databaseClient;
    private final String storagePrefix;

    public ProjectFileRepository(DatabaseClient databaseClient, @Value("${aws.s3.storage-prefix:}") String storagePrefix) {
        if (!storagePrefix.isEmpty() && !storagePrefix.matches("[a-z0-9-]+/[0-9]{4}[.][0-9]{2}[.][0-9]{2}")) {
            throw new IllegalArgumentException("S3 경로 설정은 환경/YYYY.MM.DD 형식이어야 합니다.");
        }
        this.databaseClient = databaseClient;
        this.storagePrefix = storagePrefix;
    }

    public Mono<List<ProjectFileListItem>> findAllOwned(long projectId, long userId) {
        return databaseClient.sql("""
                SELECT f.id, f.file_type::text AS file_type, f.original_name, f.file_size, f.status,
                       j.status AS parsing_status, j.error_code AS parsing_error_code
                FROM projects p
                JOIN users u ON u.id = p.user_id AND u.deleted_at IS NULL
                LEFT JOIN project_files f ON f.project_id = p.id AND f.deleted_at IS NULL
                LEFT JOIN project_file_parsing_jobs j ON j.file_id = f.id
                WHERE p.id = :projectId AND p.user_id = :userId AND p.deleted_at IS NULL
                ORDER BY f.file_type, f.id
                """)
                .bind("projectId", projectId)
                .bind("userId", userId)
                .<Optional<ProjectFileListItem>>map((row, metadata) -> {
                    // 프로젝트는 있지만 파일이 없으면 LEFT JOIN이 파일 ID를 null로 반환한다.
                    Long fileId = row.get("id", Long.class);
                    if (fileId == null) {
                        return Optional.empty();
                    }
                    return Optional.of(new ProjectFileListItem(fileId.toString(),
                            ProjectFileType.valueOf(row.get("file_type", String.class)),
                            row.get("original_name", String.class), row.get("file_size", Long.class),
                            row.get("status", String.class), row.get("parsing_status", String.class),
                            row.get("parsing_error_code", String.class)));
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

    public Mono<ReservedProjectFile> reserve(long projectId, long userId, ProjectFileType type,
                                         String name, InspectedFile file) {
        // 단일 종류는 다른 내용의 두 번째 파일을 거절한다.
        String conflictTarget = (type == ProjectFileType.RFP || type == ProjectFileType.ADDITIONAL)
                ? "(project_id, file_type, content_sha256, file_extension) WHERE file_type IN ('RFP', 'ADDITIONAL')"
                : "(project_id, file_type) WHERE file_type IN ('PROPOSAL', 'EXPECTED_QA')";
        return databaseClient.sql("""
                WITH candidate AS MATERIALIZED (
                    SELECT p.id AS project_id, nextval(pg_get_serial_sequence('project_files', 'id')) AS file_id
                    FROM projects p
                    JOIN users u ON u.id = p.user_id AND u.deleted_at IS NULL
                    WHERE p.id = :projectId AND p.user_id = :userId
                      AND p.deleted_at IS NULL AND p.status = 'UPLOADING'
                    FOR SHARE OF p, u
                )
                INSERT INTO project_files
                    (id, project_id, file_type, original_name, storage_key, content_sha256,
                     file_extension, content_type, file_size, status)
                SELECT file_id, project_id, CAST(:type AS project_file_type), :name,
                       CASE WHEN :prefix = '' THEN '' ELSE :prefix || '/' END
                       || 'projects/' || project_id || '/files/' || file_id
                       || CASE WHEN :prefix = '' THEN '' ELSE '/' || gen_random_uuid() END
                       || '/source.' || :extension,
                       :sha256, :extension, :contentType, :size, 'UPLOADING'
                FROM candidate
                ON CONFLICT %s AND deleted_at IS NULL DO UPDATE
                    SET content_sha256 = EXCLUDED.content_sha256
                    WHERE project_files.content_sha256 = EXCLUDED.content_sha256
                      AND project_files.file_extension = EXCLUDED.file_extension
                RETURNING id, original_name, storage_key, status
                """.formatted(conflictTarget))
                .bind("projectId", projectId)
                .bind("userId", userId)
                .bind("type", type.name())
                .bind("name", name)
                .bind("prefix", storagePrefix)
                .bind("sha256", file.sha256())
                .bind("extension", file.format().extension())
                .bind("size", file.size())
                .bind("contentType", file.format().getContentType())
                .map((row, metadata) -> mapReservedFile(row))
                .one();
    }

    // 상태가 UPLOADING에서 바뀐 파일만 같은 SQL 문에서 파싱 작업을 등록한다.
    public Mono<Boolean> markUploadedAndEnqueueParsing(long fileId, long projectId, long userId, String key) {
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
                    WHERE f.id = :fileId AND f.storage_key = :key AND f.deleted_at IS NULL
                    FOR NO KEY UPDATE OF f
                ), updated AS (
                    UPDATE project_files f
                    SET status = 'UPLOADED', updated_at = CURRENT_TIMESTAMP
                    FROM target
                    WHERE f.id = target.id AND target.status = 'UPLOADING'
                    RETURNING f.id
                ), queued AS (
                    INSERT INTO project_file_parsing_jobs (file_id)
                    SELECT id FROM updated
                    ON CONFLICT (file_id) DO NOTHING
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

    public Mono<Void> deleteParsingJob(long projectId, long fileId) {
        return databaseClient.sql("""
                DELETE FROM project_file_parsing_jobs j USING project_files f
                WHERE j.file_id = f.id AND f.id = :fileId AND f.project_id = :projectId
                """)
                .bind("projectId", projectId).bind("fileId", fileId)
                .fetch().rowsUpdated().then();
    }

    public Mono<Long> cancelFile(long projectId, long fileId) {
        return databaseClient.sql("""
                UPDATE project_files SET deleted_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP
                WHERE project_id = :projectId AND id = :fileId AND deleted_at IS NULL
                """)
                .bind("projectId", projectId).bind("fileId", fileId)
                .fetch().rowsUpdated();
    }

    private static ReservedProjectFile mapReservedFile(Row row) {
        return new ReservedProjectFile(
                row.get("id", Long.class),
                row.get("original_name", String.class),
                row.get("storage_key", String.class),
                "UPLOADED".equals(row.get("status", String.class)));
    }
}
