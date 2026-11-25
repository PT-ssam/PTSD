package com.ptssam.backendapi.domain.projects.repository;


import com.ptssam.backendapi.domain.projects.dto.ProjectSessionSummary;
import com.ptssam.backendapi.domain.sessions.entity.SessionMode;
import com.ptssam.backendapi.domain.projects.dto.ProjectDetailResponse;
import com.ptssam.backendapi.domain.projects.dto.ProjectInfoResponse;
import com.ptssam.backendapi.domain.projects.dto.ProjectResponse;
import com.ptssam.backendapi.domain.projects.dto.ProjectSearchResponse;
import com.ptssam.backendapi.domain.projects.dto.TrashedProjectResponse;
import com.ptssam.backendapi.domain.projects.entity.DocumentJobStatus;
import com.ptssam.backendapi.domain.projects.entity.ProjectFileType;
import com.ptssam.backendapi.domain.projects.entity.ProjectStatus;
import io.r2dbc.spi.Row;
import lombok.RequiredArgsConstructor;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.stereotype.Repository;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.time.format.DateTimeFormatter;
import com.ptssam.backendapi.domain.sessions.entity.SessionStatus;
import java.util.List;
import java.util.Map;
import java.util.Optional;

@Repository
@RequiredArgsConstructor
public class ProjectRepository {

    private final DatabaseClient databaseClient;

    public Mono<Long> insert(long userId, String title, OffsetDateTime presentationAt) {
        // 활성 사용자만 생성할 수 있고, 저장 중에는 해당 계정의 탈퇴 갱신을 막는다.
        var insert = databaseClient.sql("""
                INSERT INTO projects (user_id, title, presentation_at)
                SELECT id, :title, :presentationAt
                FROM users
                WHERE id = :userId AND deleted_at IS NULL
                FOR SHARE
                RETURNING id
                """)
                .bind("userId", userId)
                .bind("title", title);
        insert = presentationAt == null ? insert.bindNull("presentationAt", OffsetDateTime.class)
                : insert.bind("presentationAt", presentationAt);
        return insert.mapValue(Long.class).one();
    }

    public Mono<List<ProjectSessionSummary>> findSessionHistory(long projectId, long userId, SessionMode mode) {
        // 시작한 회차 전체에 번호를 매긴 뒤 평가 완료만 표시한다. 같은 시각에는 ID로 순서를 고정한다.
        var query = databaseClient.sql("""
                SELECT h.id, h.mode::text AS mode, h.round_number, h.status::text AS status, h.started_at, h.ended_at
                FROM projects p
                JOIN users u ON u.id = p.user_id AND u.deleted_at IS NULL
                LEFT JOIN LATERAL (
                    SELECT s.id, s.mode, s.status, s.started_at, s.ended_at,
                           ROW_NUMBER() OVER (PARTITION BY s.mode ORDER BY s.started_at, s.id) AS round_number
                    FROM sessions s
                    WHERE s.project_id = p.id AND s.user_id = p.user_id AND s.started_at IS NOT NULL
                      AND (CAST(:mode AS session_mode) IS NULL OR s.mode = CAST(:mode AS session_mode))
                ) h ON h.status = 'EVALUATED'
                WHERE p.id = :projectId AND p.user_id = :userId AND p.deleted_at IS NULL
                ORDER BY h.started_at DESC, h.id DESC
                """)
                .bind("projectId", projectId)
                .bind("userId", userId);
        query = mode == null ? query.bindNull("mode", String.class) : query.bind("mode", mode.name());
        return query.<Optional<ProjectSessionSummary>>map((row, metadata) -> {
                    Long id = row.get("id", Long.class);
                    if (id == null) return Optional.empty();
                    return Optional.of(new ProjectSessionSummary(id.toString(),
                            SessionMode.valueOf(row.get("mode", String.class)), row.get("round_number", Long.class),
                            SessionStatus.valueOf(row.get("status", String.class)), utc(row, "started_at"), utc(row, "ended_at")));
                })
                .all().collectList()
                .filter(rows -> !rows.isEmpty())
                .map(rows -> rows.stream().flatMap(Optional::stream).toList());
    }

    public Mono<ProjectInfoResponse> updateInfo(long userId, long projectId, String title,
                                                boolean hasPresentationAt, OffsetDateTime presentationAt) {
        // 활성 사용자 행에 공유 잠금을 잡아 탈퇴와 수정 중 먼저 시작된 갱신이 끝날 때까지 기다린다.
        var update = databaseClient.sql("""
                WITH active_owner AS MATERIALIZED (
                    SELECT id FROM users WHERE id = :userId AND deleted_at IS NULL FOR SHARE
                )
                UPDATE projects p
                SET title = COALESCE(:title, p.title),
                    presentation_at = CASE WHEN :hasDate THEN :date ELSE p.presentation_at END,
                    updated_at = CURRENT_TIMESTAMP
                FROM active_owner u
                WHERE p.id = :projectId AND p.user_id = u.id AND p.deleted_at IS NULL
                RETURNING p.id, p.title, p.presentation_at
                """)
                .bind("projectId", projectId).bind("userId", userId).bind("hasDate", hasPresentationAt);
        update = title == null ? update.bindNull("title", String.class) : update.bind("title", title);
        update = presentationAt == null ? update.bindNull("date", OffsetDateTime.class) : update.bind("date", presentationAt);
        return update.map((row, metadata) -> new ProjectInfoResponse(
                        row.get("id", Long.class).toString(), row.get("title", String.class), utc(row, "presentation_at")))
                .one();
    }

    // 회원탈퇴와 경합하면 활성 소유자 확인을 먼저 마친 요청이 프로젝트를 갱신한다.
    public Mono<Long> softDelete(long userId, long projectId) {
        return databaseClient.sql("""
                WITH active_owner AS MATERIALIZED (
                    SELECT id FROM users WHERE id = :userId AND deleted_at IS NULL FOR SHARE
                )
                UPDATE projects p SET deleted_at = CURRENT_TIMESTAMP
                FROM active_owner u
                WHERE p.id = :projectId AND p.user_id = u.id AND p.deleted_at IS NULL
                """)
                .bind("projectId", projectId)
                .bind("userId", userId)
                .fetch().rowsUpdated();
    }

    // 삭제와 복구는 같은 프로젝트 행을 갱신한다. 재요청도 소유권 확인 후 같은 ID를 반환한다.
    public Mono<ProjectResponse> restore(long userId, long projectId) {
        return databaseClient.sql("""
                WITH active_owner AS MATERIALIZED (
                    SELECT id FROM users WHERE id = :userId AND deleted_at IS NULL FOR SHARE
                )
                UPDATE projects p SET deleted_at = NULL
                FROM active_owner u
                WHERE p.id = :projectId AND p.user_id = u.id
                RETURNING p.id, p.status::text AS status
                """)
                .bind("projectId", projectId)
                .bind("userId", userId)
                .map((row, metadata) -> new ProjectResponse(row.get("id", Long.class).toString(),
                        ProjectStatus.valueOf(row.get("status", String.class))))
                .one();
    }

    public Flux<TrashedProjectResponse> findTrashedOwned(long userId, long offset, int size) {
        return databaseClient.sql("""
                SELECT p.id, p.title, p.status::text AS status, p.created_at, p.presentation_at, p.deleted_at
                FROM projects p
                JOIN users u ON u.id = p.user_id AND u.deleted_at IS NULL
                WHERE p.user_id = :userId AND p.deleted_at IS NOT NULL
                ORDER BY p.deleted_at DESC, p.id DESC
                LIMIT :size OFFSET :offset
                """)
                .bind("userId", userId)
                .bind("size", size)
                .bind("offset", offset)
                .map((row, metadata) -> new TrashedProjectResponse(row.get("id", Long.class).toString(),
                        row.get("title", String.class), ProjectStatus.valueOf(row.get("status", String.class)),
                        utc(row, "created_at"), utc(row, "presentation_at"), utc(row, "deleted_at")))
                .all();
    }

    // 소유자의 프로젝트 상태를 조회하고, 완료 검증 중 파일 등록과 상태 변경을 잠금으로 조율한다.
    public Mono<ProjectStatus> lockOwnedStatus(long projectId, long userId) {
        return databaseClient.sql("""
            SELECT p.status::text
            FROM projects p
            JOIN users u ON u.id = p.user_id AND u.deleted_at IS NULL
            WHERE p.id = :projectId AND p.user_id = :userId AND p.deleted_at IS NULL
            FOR NO KEY UPDATE OF p FOR SHARE OF u
            """)
                .bind("projectId", projectId)
                .bind("userId", userId)
                .mapValue(String.class)
                .one()
                .map(ProjectStatus::valueOf);
    }

    // 프로젝트 잠금을 잡은 뒤 필수 종류별 업로드 완료 여부와 진행 중인 업로드를 검사한다.
    public Mono<ProjectStatus> startProcessing(long projectId) {
        return databaseClient.sql("""
            UPDATE projects
            SET status = 'PROCESSING', updated_at = CURRENT_TIMESTAMP
            WHERE id = :projectId AND status = 'UPLOADING'
              AND (
                  SELECT COUNT(*) FILTER (WHERE file_type = 'RFP') >= 1
                     AND COUNT(*) FILTER (WHERE file_type = 'PROPOSAL') = 1
                  FROM project_files
                  WHERE project_id = :projectId AND deleted_at IS NULL AND status = 'UPLOADED'
              )
              AND NOT EXISTS (
                  SELECT 1
                  FROM project_files
                  WHERE project_id = :projectId AND deleted_at IS NULL AND status = 'UPLOADING'
              )
            RETURNING status::text
            """)
                .bind("projectId", projectId)
                .mapValue(String.class)
                .one()
                .map(ProjectStatus::valueOf);
    }

    /**
     * 모든 RFP와 제안서, 등록된 예상 Q&A·추가자료의 S3 키를 저장하고 문서 처리 작업을 PENDING으로 등록한다.
     * 프로젝트 행을 잠근 트랜잭션에서 호출하며, 재호출 시 기존 작업 ID와 스냅샷을 보존한다.
     *
     * UPLOADED는 S3 저장이 끝난 파일의 상태다. AI가 접수한 뒤 실제 처리 성공을 통지하면
     * 후속 결과 처리에서 작업을 SUCCEEDED로, 프로젝트를 READY로 바꾼다.
     *
     * @return 새 작업을 저장했거나 기존 작업이 있으면 true
     */
    public Mono<Boolean> ensureDocumentJob(long projectId) {
        return databaseClient.sql("""
                WITH inserted AS (
                    INSERT INTO project_document_jobs (project_id, files)
                    SELECT :projectId,
                           jsonb_agg(jsonb_build_object('fileId', id::text, 'fileType', file_type, 'storageKey', storage_key)
                                     ORDER BY file_type, id)
                    FROM project_files
                    WHERE project_id = :projectId AND deleted_at IS NULL AND status = 'UPLOADED'
                      AND file_type IN ('RFP', 'PROPOSAL', 'EXPECTED_QA', 'ADDITIONAL')
                    HAVING COUNT(*) FILTER (WHERE file_type = 'RFP') >= 1
                       AND COUNT(*) FILTER (WHERE file_type = 'PROPOSAL') = 1
                       AND NOT EXISTS (
                           SELECT 1 FROM project_files
                           WHERE project_id = :projectId AND deleted_at IS NULL AND status = 'UPLOADING'
                       )
                    ON CONFLICT (project_id) DO NOTHING
                    RETURNING job_id
                )
                SELECT EXISTS (SELECT 1 FROM inserted)
                    OR EXISTS (SELECT 1 FROM project_document_jobs WHERE project_id = :projectId)
                """)
                .bind("projectId", projectId)
                .mapValue(Boolean.class)
                .one();
    }

    public Flux<ProjectSearchResponse> findAllOwned(long userId) {
        // 파일과 회차를 따로 집계해 여러 파일과 회차가 있는 프로젝트도 한 행으로 반환한다.
        return databaseClient.sql("""
            SELECT p.id, p.title, p.status::text AS status, p.created_at, p.presentation_at,
                   f.rfp, f.proposal, f.expected_qa, f.additional, f.uploaded, f.parsed,
                   s.session_count, s.practice_session_count, s.real_session_count, s.last_started_at
            FROM projects p
            JOIN users u ON u.id = p.user_id AND u.deleted_at IS NULL
            CROSS JOIN LATERAL (
                SELECT COUNT(*) FILTER (WHERE file_type = 'RFP') AS rfp,
                       COUNT(*) FILTER (WHERE file_type = 'PROPOSAL') AS proposal,
                       COUNT(*) FILTER (WHERE file_type = 'EXPECTED_QA') AS expected_qa,
                       COUNT(*) FILTER (WHERE file_type = 'ADDITIONAL') AS additional,
                       COUNT(*) FILTER (WHERE pf.status = 'UPLOADED') AS uploaded,
                       COUNT(*) FILTER (WHERE j.status = 'SUCCEEDED') AS parsed
                FROM project_files pf
                LEFT JOIN project_file_parsing_jobs j ON j.file_id = pf.id
                WHERE pf.project_id = p.id AND pf.deleted_at IS NULL
            ) f
            CROSS JOIN LATERAL (
                SELECT COUNT(*) AS session_count,
                       COUNT(*) FILTER (WHERE mode = 'PRACTICE') AS practice_session_count,
                       COUNT(*) FILTER (WHERE mode = 'REAL') AS real_session_count,
                       MAX(started_at) AS last_started_at
                FROM sessions
                WHERE project_id = p.id AND started_at IS NOT NULL
            ) s
            WHERE p.user_id = :userId AND p.deleted_at IS NULL
            ORDER BY p.created_at DESC, p.id DESC
            """)
                .bind("userId", userId)
                .map((row, metadata) -> mapSummary(row))
                .all();
    }

    // 최초 공개 전에는 등록 서비스와 동일하게 프로젝트의 유일한 구성만 후보로 인정한다.
    public Mono<ProjectDetailResponse> findOwnedDetail(long projectId, long userId) {
        return databaseClient.sql("""
                SELECT p.id, p.title, p.status::text AS status, p.created_at, p.presentation_at,
                       j.status AS job_status, j.error_code, pg.persona_set_id, candidates.candidate_count, p.initial_persona_set_id,
                       pg.status::text AS generation_status, pg.error_code AS generation_error
                FROM projects p
                JOIN users u ON u.id = p.user_id AND u.deleted_at IS NULL
                LEFT JOIN project_document_jobs j ON j.project_id = p.id
                LEFT JOIN LATERAL (
                    SELECT count(*) AS candidate_count, min(c.persona_set_id) AS set_id
                    FROM (
                        SELECT ps.persona_set_id FROM persona_sets ps
                        WHERE ps.project_id = p.id AND
                              (p.initial_persona_set_id IS NULL OR ps.persona_set_id = p.initial_persona_set_id)
                        LIMIT 2
                    ) c
                ) candidates ON true
                LEFT JOIN persona_generation_jobs pg ON candidates.candidate_count = 1
                        AND pg.persona_set_id = candidates.set_id
                WHERE p.id = :projectId AND p.user_id = :userId AND p.deleted_at IS NULL
                """)
                .bind("projectId", projectId)
                .bind("userId", userId)
                .map((row, metadata) -> {
                    String jobStatus = row.get("job_status", String.class);
                    return new ProjectDetailResponse(
                            row.get("id", Long.class).toString(), row.get("title", String.class),
                            ProjectStatus.valueOf(row.get("status", String.class)),
                            createdAt(row), utc(row, "presentation_at"),
                            jobStatus == null ? null : DocumentJobStatus.valueOf(jobStatus),
                            row.get("error_code", String.class),
                            initialGeneration(row));
                })
                .one();
    }

    private static ProjectDetailResponse.InitialPersonaGeneration initialGeneration(Row row) {
        long count = row.get("candidate_count", Long.class);
        if (count == 0 && row.get("initial_persona_set_id", Long.class) == null) return null;
        Long setId = row.get("persona_set_id", Long.class);
        if (setId == null) {
            // 후보 중복·작업 누락·잘못된 공개 포인터는 등록 대기와 구분한다.
            return new ProjectDetailResponse.InitialPersonaGeneration(null, null, "INITIAL_PERSONA_SET_CONFLICT");
        }
        return new ProjectDetailResponse.InitialPersonaGeneration(setId.toString(),
                row.get("generation_status", String.class), row.get("generation_error", String.class));
    }

    private static ProjectSearchResponse mapSummary(Row row) {
        return new ProjectSearchResponse(
                row.get("id", Long.class).toString(),
                row.get("title", String.class),
                ProjectStatus.valueOf(row.get("status", String.class)),
                createdAt(row), utc(row, "presentation_at"),
                Map.of(ProjectFileType.RFP, row.get("rfp", Long.class),
                        ProjectFileType.PROPOSAL, row.get("proposal", Long.class),
                        ProjectFileType.EXPECTED_QA, row.get("expected_qa", Long.class),
                        ProjectFileType.ADDITIONAL, row.get("additional", Long.class)),
                row.get("uploaded", Long.class), row.get("parsed", Long.class),
                row.get("session_count", Long.class), row.get("practice_session_count", Long.class),
                row.get("real_session_count", Long.class), utc(row, "last_started_at"));
    }

    private static String createdAt(Row row) {
        return row.get("created_at", OffsetDateTime.class)
                .withOffsetSameInstant(ZoneOffset.UTC)
                .format(DateTimeFormatter.ISO_OFFSET_DATE_TIME);
    }

    private static String utc(Row row, String column) {
        var value = row.get(column, OffsetDateTime.class);
        return value == null ? null : value.toInstant().toString();
    }
}
