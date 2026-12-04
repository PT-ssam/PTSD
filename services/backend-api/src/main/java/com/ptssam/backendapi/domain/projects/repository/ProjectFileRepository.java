package com.ptssam.backendapi.domain.projects.repository;

import com.ptssam.backendapi.domain.projects.dto.InspectedFile;
import com.ptssam.backendapi.domain.projects.dto.ProjectFileListItem;
import com.ptssam.backendapi.domain.projects.dto.ReservedProjectFile;
import com.ptssam.backendapi.domain.projects.entity.ProjectFileType;
import com.ptssam.backendapi.global.config.FileStoragePaths;
import io.r2dbc.spi.Row;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.stereotype.Repository;
import org.springframework.transaction.annotation.Isolation;
import org.springframework.transaction.annotation.Transactional;
import reactor.core.publisher.Mono;

import java.util.List;
import java.util.Optional;

@Repository
public class ProjectFileRepository {
    private final DatabaseClient databaseClient;
    private final String storagePrefix;

    // 최초 제출본에서 계속 쓰는 파일은 수정 중에도 취소할 수 없다.
    private static final String LOCKED_DURING_REPAIR = """
            p.status = 'UPLOADING' AND EXISTS (
                SELECT 1 FROM project_document_jobs previous
                CROSS JOIN LATERAL jsonb_array_elements(previous.files) submitted(file)
                WHERE previous.project_id = p.id AND previous.status = 'FAILED'
                  AND submitted.file->>'fileId' = f.id::text
            )
            """;

    public ProjectFileRepository(DatabaseClient databaseClient, FileStoragePaths storagePaths) {
        this.databaseClient = databaseClient;
        this.storagePrefix = storagePaths.prefix();
    }

    public Mono<List<ProjectFileListItem>> findAllOwned(long projectId, long userId) {
        return databaseClient.sql("""
                SELECT f.id, f.file_type::text AS file_type, f.original_name, f.file_size, f.status,
                       j.status AS parsing_status, j.error_code AS parsing_error_code,
                       (%s) AS locked_during_repair
                FROM projects p
                JOIN users u ON u.id = p.user_id AND u.deleted_at IS NULL
                LEFT JOIN project_files f ON f.project_id = p.id AND f.deleted_at IS NULL
                LEFT JOIN project_file_parsing_jobs j ON j.file_id = f.id
                WHERE p.id = :projectId AND p.user_id = :userId AND p.deleted_at IS NULL
                ORDER BY f.file_type, f.id
                """.formatted(LOCKED_DURING_REPAIR))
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
                            row.get("parsing_error_code", String.class),
                            Boolean.TRUE.equals(row.get("locked_during_repair", Boolean.class))));
                })
                .all()
                .collectList()
                .filter(rows -> !rows.isEmpty())
                .map(rows -> rows.stream().flatMap(Optional::stream).toList());
    }

    // 구형 보고서의 합성 Markdown 문단 번호는 파일 내 원문 순번과 다르다.
    // 같은 위치가 여러 인용문에 쓰였으면 어느 문구인지 확정할 수 없다.
    public Mono<String> findLegacyReportQuote(long projectId, long fileId, String elementId) {
        return databaseClient.sql("""
                SELECT min(ref->>'quote') AS quote
                FROM sessions s
                JOIN session_reports r ON r.session_id = s.id
                CROSS JOIN LATERAL (
                    SELECT jsonb_path_query(r.report, '$.questions[*].evidence[*]') AS ref
                    UNION ALL
                    SELECT jsonb_path_query(r.report, '$.questions[*].claimChecks[*].evidence')
                ) refs
                WHERE s.project_id = :project AND ref->>'fileId' = :file
                  AND ref->>'elementId' = :element AND btrim(ref->>'quote') <> ''
                HAVING count(DISTINCT ref->>'quote') = 1
                """)
                .bind("project", projectId).bind("file", Long.toString(fileId)).bind("element", elementId)
                .mapValue(String.class).one();
    }

    // 소유한 활성 파일의 성공한 파싱본만 읽는다. 저장된 재파싱 키를 기본 경로보다 우선한다.
    public Mono<String> findOwnedParsedDocumentKey(long userId, long projectId, long fileId) {
        return databaseClient.sql("""
                SELECT COALESCE(%s, 'projects/' || p.id || '/files/' || f.id || '/file-jobs/v1/parsed/doc.json')
                FROM project_files f
                JOIN projects p ON p.id = f.project_id AND p.deleted_at IS NULL
                JOIN users u ON u.id = p.user_id AND u.deleted_at IS NULL
                JOIN project_file_parsing_jobs j ON j.file_id = f.id AND j.status = 'SUCCEEDED'
                WHERE p.id = :projectId AND p.user_id = :userId AND f.id = :fileId
                  AND f.deleted_at IS NULL AND f.status = 'UPLOADED'
                """.formatted(FileArtifactPaths.documentKey("j.doc_json_key", "f.storage_key")))
                .bind("userId", userId)
                .bind("projectId", projectId)
                .bind("fileId", fileId)
                .mapValue(String.class)
                .one();
    }

    public Mono<Boolean> isOwnedUploadAllowed(long projectId, long userId, long analysisAttempt) {
        return checkUploadAccess(projectId, userId, analysisAttempt, false);
    }

    private Mono<Boolean> checkUploadAccess(long projectId, long userId, long analysisAttempt, boolean lock) {
        return databaseClient.sql("""
                SELECT p.status = 'UPLOADING' AND p.analysis_attempt = :attempt
                FROM projects p
                JOIN users u ON u.id = p.user_id AND u.deleted_at IS NULL
                WHERE p.id = :projectId AND p.user_id = :userId AND p.deleted_at IS NULL
                """ + (lock ? "FOR NO KEY UPDATE OF p FOR SHARE OF u" : ""))
                .bind("projectId", projectId)
                .bind("userId", userId)
                .bind("attempt", analysisAttempt)
                .mapValue(Boolean.class)
                .one();
    }

    @Transactional(isolation = Isolation.READ_COMMITTED)
    public Mono<ReservedProjectFile> reserve(long projectId, long userId, ProjectFileType type,
                                             String name, InspectedFile file, Long retryFileId, long analysisAttempt) {
        // 프로젝트 잠금을 얻은 뒤 회차를 확인한다. 파일 수는 잠금 대기 중 커밋된 예약까지 별도 문장에서 읽는다.
        return checkUploadAccess(projectId, userId, analysisAttempt, true)
                .filter(Boolean.TRUE::equals)
                .flatMap(allowed -> retryFileId == null ? reserveUnderLock(projectId, type, name, file)
                        : findRetryUnderLock(projectId, type, retryFileId, file));
    }

    private Mono<ReservedProjectFile> findRetryUnderLock(long projectId, ProjectFileType type,
                                                         long retryFileId, InspectedFile file) {
        return databaseClient.sql("""
                SELECT id, original_name, storage_key, status FROM project_files
                WHERE id = :id AND project_id = :project AND file_type = CAST(:type AS project_file_type)
                  AND deleted_at IS NULL AND content_sha256 = :sha AND file_extension = :extension
                """).bind("id", retryFileId).bind("project", projectId).bind("type", type.name())
                .bind("sha", file.sha256()).bind("extension", file.format().extension())
                .map((row, metadata) -> mapReservedFile(row)).one();
    }

    private Mono<ReservedProjectFile> reserveUnderLock(long projectId, ProjectFileType type,
                                                       String name, InspectedFile file) {
        String conflictTarget = type == ProjectFileType.EXPECTED_QA
                ? "(project_id, file_type) WHERE file_type = 'EXPECTED_QA'"
                : "(project_id, file_type, content_sha256, file_extension) WHERE file_type IN ('RFP', 'PROPOSAL', 'ADDITIONAL')";
        return databaseClient.sql("""
                WITH candidate AS (
                    SELECT CAST(:projectId AS bigint) AS project_id, nextval(pg_get_serial_sequence('project_files', 'id')) AS file_id
                    FROM project_files
                    WHERE project_id = :projectId AND file_type = CAST(:type AS project_file_type) AND deleted_at IS NULL
                    HAVING count(*) < :fileLimit OR bool_or(content_sha256 = :sha256 AND file_extension = :extension)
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
                .bind("fileLimit", type == ProjectFileType.EXPECTED_QA ? 1 : 5)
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
    public Mono<Boolean> markUploadedAndEnqueueParsing(long fileId, long projectId, long userId, String key, long analysisAttempt) {
        return databaseClient.sql("""
                WITH owned AS MATERIALIZED (
                    SELECT p.id
                    FROM projects p
                    JOIN users u ON u.id = p.user_id AND u.deleted_at IS NULL
                    WHERE p.id = :projectId AND p.user_id = :userId
                      AND p.deleted_at IS NULL AND p.status = 'UPLOADING'
                      AND p.analysis_attempt = :attempt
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
                .bind("attempt", analysisAttempt)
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

    public Mono<Boolean> isLockedDuringRepair(long projectId, long fileId) {
        return databaseClient.sql("""
                SELECT EXISTS (
                    SELECT 1 FROM projects p JOIN project_files f ON f.project_id = p.id
                    WHERE p.id = :projectId AND f.id = :fileId AND f.deleted_at IS NULL AND (%s)
                )
                """.formatted(LOCKED_DURING_REPAIR))
                .bind("projectId", projectId).bind("fileId", fileId).mapValue(Boolean.class).one();
    }

    private static ReservedProjectFile mapReservedFile(Row row) {
        return new ReservedProjectFile(
                row.get("id", Long.class),
                row.get("original_name", String.class),
                row.get("storage_key", String.class),
                "UPLOADED".equals(row.get("status", String.class)));
    }
}
