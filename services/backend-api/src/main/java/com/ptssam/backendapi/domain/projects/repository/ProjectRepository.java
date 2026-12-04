package com.ptssam.backendapi.domain.projects.repository;


import com.ptssam.backendapi.domain.projects.dto.ProjectSessionScore;
import com.ptssam.backendapi.domain.projects.dto.ProjectSessionSummary;
import com.ptssam.backendapi.domain.sessions.entity.SessionMode;
import com.ptssam.backendapi.domain.projects.dto.ProjectDetailResponse;
import com.ptssam.backendapi.domain.projects.dto.ProjectInfoResponse;
import com.ptssam.backendapi.domain.projects.dto.ProjectFailureDetail;
import tools.jackson.databind.ObjectMapper;
import com.ptssam.backendapi.domain.projects.dto.ProjectResponse;
import com.ptssam.backendapi.domain.projects.dto.ProjectSearchResponse;
import com.ptssam.backendapi.domain.projects.dto.TrashedProjectResponse;
import com.ptssam.backendapi.domain.projects.entity.DocumentJobStatus;
import com.ptssam.backendapi.domain.projects.entity.FailureStage;
import com.ptssam.backendapi.domain.projects.entity.ProjectFileType;
import com.ptssam.backendapi.domain.projects.entity.ProjectStatus;
import com.ptssam.backendapi.domain.projects.exception.ProjectTitleConflictException;
import com.ptssam.backendapi.domain.projects.dto.PreparationProgress;
import com.ptssam.backendapi.domain.projects.service.PreparationProgressReader;
import com.ptssam.backendapi.domain.projects.dto.ProgressRead;
import static com.ptssam.backendapi.domain.projects.dto.PreparationProgress.Stage.*;
import java.util.UUID;
import java.util.function.Function;
import com.ptssam.backendapi.domain.projects.dto.ProjectPreparationResponse;
import io.r2dbc.spi.Row;
import lombok.RequiredArgsConstructor;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.stereotype.Repository;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

import java.math.BigDecimal;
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
    private final ObjectMapper objectMapper;

    public Mono<Long> insert(long userId, String title, OffsetDateTime presentationAt) {
        // 활성 사용자만 생성할 수 있고, 저장 중에는 해당 계정의 탈퇴 갱신을 막는다.
        // 활성 사용자가 있지만 삽입 결과가 비어 있으면 지정한 제목 인덱스와 충돌한 것이다.
        var insert = databaseClient.sql("""
                WITH active_owner AS MATERIALIZED (
                    SELECT id FROM users WHERE id = :userId AND deleted_at IS NULL FOR SHARE
                ), created AS (
                    INSERT INTO projects (user_id, title, presentation_at)
                    SELECT id, :title, :presentationAt FROM active_owner
                    ON CONFLICT (user_id, title COLLATE "C") WHERE deleted_at IS NULL DO NOTHING
                    RETURNING id
                )
                SELECT created.id FROM active_owner LEFT JOIN created ON TRUE
                """)
                .bind("userId", userId)
                .bind("title", title);
        insert = presentationAt == null ? insert.bindNull("presentationAt", OffsetDateTime.class)
                : insert.bind("presentationAt", presentationAt);
        return insert.map((row, metadata) -> Optional.ofNullable(row.get("id", Long.class))).one()
                .flatMap(id -> Mono.justOrEmpty(id).switchIfEmpty(Mono.error(ProjectTitleConflictException::new)));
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
                    WHERE s.project_id = p.id AND s.user_id = p.user_id AND s.status <> 'CANCELLED' AND s.started_at IS NOT NULL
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

    public Mono<List<ProjectSessionScore>> findSessionScores(long projectId, long userId, SessionMode mode) {
        // 회차 번호는 이력 조회와 같게 모드별 시작 순서로 매기고, 보고서가 저장된 평가 완료 회차만 점수와 함께 반환한다.
        var query = databaseClient.sql("""
                SELECT h.id, h.mode::text AS mode, h.round_number, h.started_at, h.ended_at, h.completed_at,
                       metrics.accuracy, metrics.logic, metrics.persuasion, metrics.attitude, metrics.average,
                       CASE WHEN jsonb_typeof(h.report -> 'durationMs') = 'number'
                            THEN round((h.report ->> 'durationMs')::numeric)::bigint END AS duration_ms,
                       CASE WHEN jsonb_typeof(h.report -> 'counts' -> 'questions') = 'number'
                            THEN round((h.report -> 'counts' ->> 'questions')::numeric)::int END AS question_count,
                       CASE WHEN jsonb_typeof(h.report -> 'counts' -> 'followups') = 'number'
                            THEN round((h.report -> 'counts' ->> 'followups')::numeric)::int END AS followup_count,
                       CASE WHEN jsonb_typeof(h.report -> 'rfpConvertedScore' -> 'total') = 'number'
                            THEN (h.report -> 'rfpConvertedScore' ->> 'total')::numeric END AS rfp_score
                FROM projects p
                JOIN users u ON u.id = p.user_id AND u.deleted_at IS NULL
                LEFT JOIN LATERAL (
                    SELECT n.id, n.mode, n.started_at, n.ended_at, n.round_number, job.completed_at, report.report
                    FROM (
                        SELECT s.id, s.mode, s.status, s.started_at, s.ended_at,
                               ROW_NUMBER() OVER (PARTITION BY s.mode ORDER BY s.started_at, s.id) AS round_number
                        FROM sessions s
                        WHERE s.project_id = p.id AND s.user_id = p.user_id AND s.status <> 'CANCELLED' AND s.started_at IS NOT NULL
                    ) n
                    JOIN evaluation_jobs job ON job.session_id = n.id AND job.status = 'SUCCEEDED'
                    JOIN session_reports report ON report.session_id = n.id
                    WHERE n.status = 'EVALUATED'
                      AND (CAST(:mode AS session_mode) IS NULL OR n.mode = CAST(:mode AS session_mode))
                ) h ON TRUE
                LEFT JOIN LATERAL (
                    SELECT MAX(value) FILTER (WHERE code = 'ACCURACY') AS accuracy,
                           MAX(value) FILTER (WHERE code = 'LOGIC') AS logic,
                           MAX(value) FILTER (WHERE code = 'PERSUASIVENESS') AS persuasion,
                           MAX(value) FILTER (WHERE code = 'ATTITUDE') AS attitude,
                           ROUND(AVG(value), 1) AS average
                    FROM (VALUES ('ACCURACY'), ('LOGIC'), ('PERSUASIVENESS'), ('ATTITUDE')) c(code)
                    CROSS JOIN LATERAL (
                        SELECT (h.report -> 'summary' ->> c.code)::numeric AS value
                        WHERE jsonb_typeof(h.report -> 'summary' -> c.code) = 'number'
                    ) metric
                ) metrics ON TRUE
                WHERE p.id = :projectId AND p.user_id = :userId AND p.deleted_at IS NULL
                ORDER BY h.started_at DESC, h.id DESC
                """)
                .bind("projectId", projectId)
                .bind("userId", userId);
        query = mode == null ? query.bindNull("mode", String.class) : query.bind("mode", mode.name());
        return query.<Optional<ProjectSessionScore>>map((row, metadata) -> {
                    Long id = row.get("id", Long.class);
                    if (id == null) return Optional.empty();
                    return Optional.of(new ProjectSessionScore(id.toString(),
                            SessionMode.valueOf(row.get("mode", String.class)), row.get("round_number", Long.class),
                            utc(row, "started_at"), utc(row, "ended_at"), utc(row, "completed_at"),
                            new ProjectSearchResponse.Metrics(row.get("accuracy", BigDecimal.class),
                                    row.get("logic", BigDecimal.class), row.get("persuasion", BigDecimal.class),
                                    row.get("attitude", BigDecimal.class)),
                            row.get("average", BigDecimal.class), row.get("duration_ms", Long.class),
                            row.get("question_count", Integer.class), row.get("followup_count", Integer.class),
                            row.get("rfp_score", BigDecimal.class)));
                })
                .all().collectList()
                .filter(rows -> !rows.isEmpty())
                .map(rows -> rows.stream().flatMap(Optional::stream).toList());
    }

    public Mono<List<DashboardOverviewSessionRow>> findDashboardOverviewSessions(long projectId, long userId) {
        // 프로젝트 접근 권한을 확인하고, 평가 완료된 회차의 보고서 원문을 시작 순서대로 일괄 조회한다.
        return databaseClient.sql("""
                SELECT h.id, h.mode::text AS mode, h.round_number, h.started_at, h.ended_at, h.completed_at,
                       h.report_version, h.report::text AS report_json
                FROM projects p
                JOIN users u ON u.id = p.user_id AND u.deleted_at IS NULL
                LEFT JOIN LATERAL (
                    SELECT n.id, n.mode, n.started_at, n.ended_at, n.round_number, job.completed_at,
                           report.report_version, report.report
                    FROM (
                        SELECT s.id, s.mode, s.status, s.started_at, s.ended_at,
                               ROW_NUMBER() OVER (PARTITION BY s.mode ORDER BY s.started_at, s.id) AS round_number
                        FROM sessions s
                        WHERE s.project_id = p.id AND s.user_id = p.user_id AND s.status <> 'CANCELLED' AND s.started_at IS NOT NULL
                    ) n
                    JOIN evaluation_jobs job ON job.session_id = n.id AND job.status = 'SUCCEEDED'
                    JOIN session_reports report ON report.session_id = n.id
                    WHERE n.status = 'EVALUATED'
                ) h ON TRUE
                WHERE p.id = :projectId AND p.user_id = :userId AND p.deleted_at IS NULL
                ORDER BY h.started_at ASC, h.id ASC
                """)
                .bind("projectId", projectId)
                .bind("userId", userId)
                .<Optional<DashboardOverviewSessionRow>>map((row, metadata) -> {
                    Long id = row.get("id", Long.class);
                    if (id == null) return Optional.empty();
                    return Optional.of(new DashboardOverviewSessionRow(id,
                            SessionMode.valueOf(row.get("mode", String.class)), row.get("round_number", Long.class),
                            utc(row, "started_at"), utc(row, "ended_at"), utc(row, "completed_at"),
                            row.get("report_version", String.class), row.get("report_json", String.class)));
                })
                .all().collectList()
                .filter(rows -> !rows.isEmpty())
                .map(rows -> rows.stream().flatMap(Optional::stream).toList());
    }

    public Mono<Map<String, String>> findProjectPersonaFieldNames(long projectId, long userId) {
        return databaseClient.sql("""
                SELECT p.persona_id, pf.name AS field_name
                FROM personas p
                JOIN projects pr ON pr.id = p.project_id AND pr.user_id = :userId AND pr.deleted_at IS NULL
                JOIN persona_fields pf ON pf.persona_field_id = p.persona_field_id
                WHERE p.project_id = :projectId
                ORDER BY p.persona_id
                """)
                .bind("projectId", projectId)
                .bind("userId", userId)
                .map((row, metadata) -> Map.entry(
                        Long.toString(row.get("persona_id", Long.class)),
                        row.get("field_name", String.class)))
                .all()
                .collectMap(Map.Entry::getKey, Map.Entry::getValue);
    }

    public Mono<Map<String, String>> findProjectQuestionTopics(long projectId, long userId) {
        // topic은 질문 표시 문구이고 criterionKey는 채점 집계 키이므로 criterionKey로 대체하지 않는다.
        return databaseClient.sql("""
                SELECT q.metadata->>'questionRef' AS question_ref,
                       COALESCE(NULLIF(BTRIM(q.metadata->>'topic'), ''),
                                NULLIF(BTRIM(q.metadata->'meta'->>'topic'), '')) AS topic
                FROM questions q
                JOIN personas p ON p.persona_id = q.persona_id
                JOIN projects pr ON pr.id = p.project_id AND pr.user_id = :userId AND pr.deleted_at IS NULL
                WHERE p.project_id = :projectId
                  AND q.metadata->>'questionRef' IS NOT NULL
                  AND COALESCE(NULLIF(BTRIM(q.metadata->>'topic'), ''),
                               NULLIF(BTRIM(q.metadata->'meta'->>'topic'), '')) IS NOT NULL
                ORDER BY q.id
                """)
                .bind("projectId", projectId)
                .bind("userId", userId)
                .map((row, metadata) -> Map.entry(
                        row.get("question_ref", String.class),
                        row.get("topic", String.class)))
                .all()
                .collectMap(Map.Entry::getKey, Map.Entry::getValue);
    }

    public record DashboardOverviewSessionRow(long sessionId, SessionMode mode, long roundNumber,
                                              String startedAt, String endedAt,
                                              String completedAt, String reportVersion, String reportJson) {}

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
                .one()
                .onErrorMap(DuplicateKeyException.class, ProjectTitleConflictException::new);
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
                .one()
                .onErrorMap(DuplicateKeyException.class, ProjectTitleConflictException::new);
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
    public Mono<ProjectStatus> startProcessing(long projectId, Long expectedAttempt) {
        var update = databaseClient.sql("""
            UPDATE projects p
            SET status = 'PROCESSING', updated_at = CURRENT_TIMESTAMP
            WHERE id = :projectId AND status = 'UPLOADING'
              AND (p.analysis_attempt = :attempt OR NOT EXISTS (
                  SELECT 1 FROM project_document_jobs j WHERE j.project_id = p.id AND j.status = 'FAILED'
              ))
              AND (
                  SELECT COUNT(*) FILTER (WHERE file_type = 'RFP') >= 1
                     AND COUNT(*) FILTER (WHERE file_type = 'PROPOSAL') >= 1
                  FROM project_files
                  WHERE project_id = :projectId AND deleted_at IS NULL AND status = 'UPLOADED'
              )
              AND NOT EXISTS (
                  SELECT 1
                  FROM project_files
                  WHERE project_id = :projectId AND deleted_at IS NULL AND status = 'UPLOADING'
              )
            RETURNING status::text
            """).bind("projectId", projectId);
        update = expectedAttempt == null ? update.bindNull("attempt", Long.class) : update.bind("attempt", expectedAttempt);
        return update
                .mapValue(String.class)
                .one()
                .map(ProjectStatus::valueOf);
    }

    // 수정 전 제출본을 지운 뒤 같은 트랜잭션에서 현재 파일 명단으로 새 작업을 만든다.
    public Mono<Void> retireFailedSubmission(long projectId) {
        return databaseClient.sql("""
                DELETE FROM project_document_jobs WHERE project_id = :project AND status = 'FAILED'
                """).bind("project", projectId).fetch().rowsUpdated().then();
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
                       AND COUNT(*) FILTER (WHERE file_type = 'PROPOSAL') >= 1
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

    private static final String FILE_TYPES = """
                COUNT(*) FILTER (WHERE file_type = 'RFP') AS rfp,
                COUNT(*) FILTER (WHERE file_type = 'PROPOSAL') AS proposal,
                COUNT(*) FILTER (WHERE file_type = 'EXPECTED_QA') AS expected_qa,
                COUNT(*) FILTER (WHERE file_type = 'ADDITIONAL') AS additional,
                """;

    private static final String FILE_COUNTS = """
            CROSS JOIN LATERAL (
                SELECT %s
                       COUNT(*) FILTER (WHERE pf.status = 'UPLOADED') AS uploaded,
                       COUNT(*) FILTER (WHERE j.status = 'SUCCEEDED') AS parsed,
                       COUNT(*) FILTER (WHERE e.status = 'SUCCEEDED') AS embedded,
                       COUNT(*) FILTER (WHERE e.index_status = 'SUCCEEDED') AS indexed
                FROM project_files pf
                LEFT JOIN project_file_parsing_jobs j ON j.file_id = pf.id
                LEFT JOIN project_file_embedding_jobs e ON e.file_id = pf.id
                WHERE pf.project_id = p.id AND pf.deleted_at IS NULL
            ) f
            """;

    private static final String PROGRESS_JOINS = """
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
                LEFT JOIN LATERAL (
                    SELECT g.persona_generation_job_id, g.attempt_no
                    FROM persona_sets ps JOIN persona_generation_jobs g USING (persona_set_id)
                    WHERE p.status = 'READY' AND ps.project_id = p.id AND ps.revision_key IS NOT NULL
                      AND g.status IN ('PENDING', 'DISPATCHED')
                    ORDER BY ps.persona_set_id DESC LIMIT 1
                ) custom ON true
                """;

    private static final String PROGRESS_COLUMNS = """
            j.job_id AS draft_job, j.status::text AS job_status,
            pg.persona_set_id, candidates.candidate_count, p.initial_persona_set_id,
            pg.persona_generation_job_id AS initial_job, pg.attempt_no AS initial_attempt,
            pg.status::text AS generation_status, custom.persona_generation_job_id AS custom_job,
            custom.attempt_no AS custom_attempt
            """;

    // 배포 실측을 반영한 누적 경계. 파일 25%, 위원 25%, 초안 질문 30%, 최종 질문 20%.
    private static final int FILE_END = 25;
    private static final int PANEL_END = 50;
    private static final int DRAFT_END = 80;
    // The AI analysis switches from panel composition to judge agents at 50.
    private static final int AI_PANEL_END = 50;

    private static <T> ProgressRead<T> progress(Row row, boolean index, Function<PreparationProgress, T> response) {
        String status = row.get("status", String.class);
        UUID draft = row.get("draft_job", UUID.class);
        String analysisKey = "analysis:" + row.get("id", Long.class) + ":" + row.get("analysis_attempt", Long.class);
        String draftKey = draft == null ? analysisKey : "draft:" + draft;
        if ("READY".equals(status)) {
            UUID custom = row.get("custom_job", UUID.class);
            if (custom == null) return new ProgressRead<>(null, p -> response.apply(new PreparationProgress(READY, 100, analysisKey)));
            String key = PreparationProgressReader.questionTrackingKey(custom, row.get("custom_attempt", Integer.class));
            return new ProgressRead<>("ptssam:prep:" + key, p -> response.apply(new PreparationProgress(QUESTION_REGENERATION, p, key)));
        }
        String doc = row.get("job_status", String.class);
        String generation = row.get("generation_status", String.class);
        if (!"PROCESSING".equals(status) || "FAILED".equals(doc) || "FAILED".equals(generation)
                || row.get("candidate_count", Long.class) > 1) {
            return new ProgressRead<>(null, p -> response.apply(null));
        }
        long total = row.get("uploaded", Long.class);
        long done = Math.min(total, row.get("parsed", Long.class)) + Math.min(total, row.get("embedded", Long.class));
        if (index) done += Math.min(total, row.get("indexed", Long.class));
        Integer filePercent = total == 0 ? null : (int) (FILE_END * done / (total * (index ? 3 : 2)));
        if (filePercent != null && filePercent < FILE_END) {
            return new ProgressRead<>(null, p -> response.apply(new PreparationProgress(FILE_ANALYSIS, filePercent, analysisKey)));
        }
        if ("PENDING".equals(generation) || "DISPATCHED".equals(generation)) {
            String key = PreparationProgressReader.questionTrackingKey(row.get("initial_job", UUID.class),
                    row.get("initial_attempt", Integer.class));
            return new ProgressRead<>("ptssam:prep:" + key, p -> response.apply(new PreparationProgress(QUESTION_GENERATION,
                    DRAFT_END + (p == null ? 0 : p * (100 - DRAFT_END) / 100), key)));
        }
        if ("SUCCEEDED".equals(doc)) {
            return new ProgressRead<>(null, p -> response.apply(new PreparationProgress(QUESTION_GENERATION, DRAFT_END, draftKey)));
        }
        boolean filesComplete = Integer.valueOf(FILE_END).equals(filePercent);
        if (!filesComplete && !"DISPATCHED".equals(doc)) {
            return new ProgressRead<>(null, p -> response.apply(new PreparationProgress(FILE_ANALYSIS, null, analysisKey)));
        }
        String key = draft == null ? null : "ptssam:prep:draft-raw:" + draft;
        return new ProgressRead<>(key, p -> {
            int raw = p == null ? 0 : p;
            if (raw < AI_PANEL_END) {
                int percent = FILE_END + raw * (PANEL_END - FILE_END) / AI_PANEL_END;
                return response.apply(new PreparationProgress(PERSONA_GENERATION, percent, draftKey));
            }
            int percent = PANEL_END + (raw - AI_PANEL_END) * (DRAFT_END - PANEL_END) / (100 - AI_PANEL_END);
            return response.apply(new PreparationProgress(QUESTION_GENERATION, percent, draftKey));
        });
    }

    private static final String SCORING_SESSION_JOIN = """
            LEFT JOIN LATERAL (
                SELECT active.id AS scoring_id, active.mode::text AS scoring_mode, active.progress AS scoring_progress,
                       (SELECT COUNT(*) FROM sessions earlier
                        WHERE earlier.project_id = p.id AND earlier.user_id = p.user_id AND earlier.mode = active.mode
                          AND earlier.status <> 'CANCELLED' AND earlier.started_at IS NOT NULL
                          AND (earlier.started_at, earlier.id) <= (active.started_at, active.id)) AS scoring_no
                FROM (
                    SELECT s.id, s.mode, s.started_at,
                           CASE WHEN job.progress_attempt_no = job.attempt_no THEN job.progress_percent END AS progress
                    FROM sessions s
                    JOIN evaluation_jobs job ON job.session_id = s.id AND job.status IN ('PENDING', 'DISPATCHED')
                    WHERE s.project_id = p.id AND s.user_id = p.user_id
                      AND s.started_at IS NOT NULL AND s.status = 'EVALUATING'
                    ORDER BY s.started_at DESC, s.id DESC
                    LIMIT 1
                ) active
            ) scoring ON TRUE
            """;

    public Flux<ProgressRead<ProjectPreparationResponse>> findOwnedProgress(long userId, List<Long> ids, boolean index) {
        return databaseClient.sql("""
                SELECT p.id, p.status::text AS status, p.analysis_attempt, %s, f.uploaded, f.parsed, f.embedded, f.indexed,
                       scoring.*
                FROM projects p JOIN users u ON u.id = p.user_id AND u.deleted_at IS NULL
                %s
                %s
                WHERE p.user_id = :owner AND p.deleted_at IS NULL AND p.id IN (:ids)
                ORDER BY p.id
                """.formatted(PROGRESS_COLUMNS, FILE_COUNTS.formatted("") + PROGRESS_JOINS, SCORING_SESSION_JOIN))
                .bind("owner", userId).bind("ids", ids)
                .map((row, metadata) -> {
                    String id = row.get("id", Long.class).toString();
                    ProjectStatus status = ProjectStatus.valueOf(row.get("status", String.class));
                    var scoring = mapScoringSession(row);
                    return progress(row, index, value -> new ProjectPreparationResponse(id, status, value, scoring));
                }).all();
    }

    public Flux<ProgressRead<ProjectSearchResponse>> findAllOwned(long userId, boolean fileIndexingEnabled) {
        // 파일과 회차를 따로 집계해 여러 파일과 회차가 있는 프로젝트도 한 행으로 반환한다.
        // 회차 번호는 모드별 시작 순서, 점수 순서는 모드와 무관하게 평가 완료 시각을 기준으로 한다.
        return databaseClient.sql("""
            SELECT p.id, p.title, p.status::text AS status, p.analysis_attempt, p.created_at, p.presentation_at,
                   f.rfp, f.proposal, f.expected_qa, f.additional, f.uploaded, f.parsed, f.embedded, f.indexed,
                   %s,
                   scoring.*, s.*
            FROM projects p
            JOIN users u ON u.id = p.user_id AND u.deleted_at IS NULL
            %s
            %s
            CROSS JOIN LATERAL (
                WITH numbered AS (
                    SELECT id, mode, status, started_at,
                           ROW_NUMBER() OVER (PARTITION BY mode ORDER BY started_at, id) AS session_no
                    FROM sessions
                    WHERE project_id = p.id AND user_id = p.user_id AND status <> 'CANCELLED' AND started_at IS NOT NULL
                ), scores AS (
                    SELECT n.id, n.mode, n.session_no, metrics.*,
                           ROW_NUMBER() OVER (ORDER BY job.completed_at DESC, n.id DESC) AS score_rank
                    FROM numbered n
                    JOIN evaluation_jobs job ON job.session_id = n.id AND job.status = 'SUCCEEDED'
                    JOIN session_reports report ON report.session_id = n.id
                    CROSS JOIN LATERAL (
                        SELECT MAX(value) FILTER (WHERE code = 'ACCURACY') AS accuracy,
                               MAX(value) FILTER (WHERE code = 'LOGIC') AS logic,
                               MAX(value) FILTER (WHERE code = 'PERSUASIVENESS') AS persuasion,
                               MAX(value) FILTER (WHERE code = 'ATTITUDE') AS attitude,
                               ROUND(AVG(value), 1) AS average
                        FROM (VALUES ('ACCURACY'), ('LOGIC'), ('PERSUASIVENESS'), ('ATTITUDE')) c(code)
                        CROSS JOIN LATERAL (
                            SELECT (report.report -> 'summary' ->> c.code)::numeric AS value
                            WHERE jsonb_typeof(report.report -> 'summary' -> c.code) = 'number'
                        ) metric
                        HAVING COUNT(*) > 0
                    ) metrics
                    WHERE n.status = 'EVALUATED'
                    ORDER BY job.completed_at DESC, n.id DESC
                    LIMIT 2
                )
                SELECT counts.*,
                       latest.id AS latest_id, latest.session_no AS latest_no, latest.mode::text AS latest_mode,
                       latest.accuracy AS latest_accuracy, latest.logic AS latest_logic,
                       latest.persuasion AS latest_persuasion, latest.attitude AS latest_attitude,
                       latest.average AS latest_average,
                       previous.id AS previous_id, previous.session_no AS previous_no, previous.mode::text AS previous_mode,
                       previous.accuracy AS previous_accuracy, previous.logic AS previous_logic,
                       previous.persuasion AS previous_persuasion, previous.attitude AS previous_attitude,
                       previous.average AS previous_average,
                       paused.id AS paused_id, paused.session_no AS paused_no, paused.mode::text AS paused_mode,
                       paused.elapsed_sec AS paused_elapsed_sec
                FROM (
                    SELECT COUNT(*) AS session_count,
                           COUNT(*) FILTER (WHERE mode = 'PRACTICE') AS practice_session_count,
                           COUNT(*) FILTER (WHERE mode = 'REAL') AS real_session_count,
                           MAX(started_at) AS last_started_at
                    FROM numbered
                ) counts
                LEFT JOIN scores latest ON latest.score_rank = 1
                LEFT JOIN scores previous ON previous.score_rank = 2
                LEFT JOIN LATERAL (
                    SELECT n.id, n.mode, n.session_no,
                           CASE WHEN jsonb_typeof(c.snapshot -> 'elapsedSec') = 'number'
                                THEN round((c.snapshot ->> 'elapsedSec')::numeric)::int END AS elapsed_sec
                    FROM numbered n
                    LEFT JOIN session_checkpoints c ON c.session_id = n.id
                    WHERE n.status = 'PAUSED'
                    ORDER BY n.started_at DESC, n.id DESC
                    LIMIT 1
                ) paused ON TRUE
            ) s
            WHERE p.user_id = :userId AND p.deleted_at IS NULL
            ORDER BY p.created_at DESC, p.id DESC
            """.formatted(PROGRESS_COLUMNS, FILE_COUNTS.formatted(FILE_TYPES) + PROGRESS_JOINS, SCORING_SESSION_JOIN))
                .bind("userId", userId)
                .map((row, metadata) -> progress(row, fileIndexingEnabled, mapSummary(row, fileIndexingEnabled)::withPreparationProgress))
                .all();
    }

    // CASE keeps this correlated aggregate off the normal polling path. Older submissions used storageKey only.
    private static final String FAILURE_DETAIL = """
            CASE WHEN p.status = 'FAILED' THEN (
                WITH submitted AS (
                    SELECT pf.id, pf.file_type, pf.original_name, min(item.ordinal) AS ordinal
                    FROM jsonb_array_elements(j.files) WITH ORDINALITY item(file, ordinal)
                    JOIN project_files pf ON pf.project_id = p.id AND pf.deleted_at IS NULL
                        AND (pf.id = (item.file->>'fileId')::bigint OR
                             (item.file->>'fileId' IS NULL AND pf.storage_key = item.file->>'storageKey'))
                    GROUP BY pf.id
                )
                SELECT jsonb_build_object(
                    'failedFiles', COALESCE(jsonb_agg(jsonb_build_object(
                        'fileId', pf.id::text, 'fileType', pf.file_type, 'originalName', pf.original_name,
                        'stage', failed.stage, 'errorCode', failed.code
                    ) ORDER BY pf.ordinal, failed.priority) FILTER (WHERE failed.stage IS NOT NULL), '[]'::jsonb),
                    'successfulFileCount', count(*) FILTER (WHERE failed.stage IS NULL AND parsing.status = 'SUCCEEDED'
                        AND embedding.status = 'SUCCEEDED' AND (NOT :requireIndex OR embedding.index_status = 'SUCCEEDED')),
                    'fileIndexingEnabled', :requireIndex
                )::text
                FROM submitted pf
                LEFT JOIN project_file_parsing_jobs parsing ON parsing.file_id = pf.id
                LEFT JOIN project_file_embedding_jobs embedding ON embedding.file_id = pf.id
                LEFT JOIN LATERAL %s ON failed.active
                HAVING count(*) > 0
            ) END AS failure_detail
            """.formatted(DocumentJobRepository.FILE_FAILURE_STAGES);

    // 최초 공개 전에는 등록 서비스와 동일하게 프로젝트의 유일한 구성만 후보로 인정한다.
    public Mono<ProgressRead<ProjectDetailResponse>> findOwnedDetail(long projectId, long userId, boolean retryEnabled, boolean requireIndex) {
        return databaseClient.sql("""
                SELECT p.id, p.title, p.status::text AS status, p.created_at, p.presentation_at,
                       %s, CASE WHEN failure.error_code = 'EXPECTED_QA_FORMAT_INVALID' THEN failure.error_code
                                ELSE j.error_code END AS error_code, f.uploaded, f.parsed, f.embedded, f.indexed,
                       pg.error_code AS generation_error, %s,
                       CASE WHEN p.status = 'FAILED' THEN
                           CASE WHEN pg.status = 'FAILED' AND j.status IS DISTINCT FROM 'FAILED' THEN 'QUESTION_GENERATION'
                                WHEN j.status = 'FAILED' THEN COALESCE(failure.stage,
                                     CASE WHEN j.files->0->>'fileId' IS NOT NULL THEN 'INITIAL_DRAFT' END)
                           END
                       END AS failure_stage,
                       p.analysis_attempt, COALESCE(
                           :retryEnabled AND p.status = 'FAILED' AND p.initial_persona_set_id IS NULL AND (%s)
                           AND ((j.status = 'FAILED' AND j.error_code IS DISTINCT FROM 'EXPECTED_QA_FORMAT_INVALID'
                                   AND failure.error_code IS DISTINCT FROM 'EXPECTED_QA_FORMAT_INVALID' AND NOT (%s))
                               OR (j.status = 'SUCCEEDED' AND pg.status = 'FAILED'
                                   AND pg.error_code IS DISTINCT FROM 'EXPECTED_QA_FORMAT_INVALID')),
                           false) AS can_retry,
                       COALESCE((%s) AND failure.file_id IS NOT NULL, false) AS can_repair_files
                FROM projects p
                JOIN users u ON u.id = p.user_id AND u.deleted_at IS NULL
                %s
                LEFT JOIN LATERAL (%s) failure ON p.status = 'FAILED' AND j.status = 'FAILED'
                    AND (j.initial_draft_request IS NULL OR j.error_code = 'EXPECTED_QA_FORMAT_INVALID')
                WHERE p.id = :projectId AND p.user_id = :userId AND p.deleted_at IS NULL
                """.formatted(PROGRESS_COLUMNS, FAILURE_DETAIL, ProjectAnalysisRetryRepository.FILE_JOB_SNAPSHOT,
                        ProjectAnalysisRetryRepository.HAS_OVERSIZED_ARTIFACT, ProjectAnalysisRetryRepository.FILE_REPAIR_SCOPE,
                        FILE_COUNTS.formatted("") + PROGRESS_JOINS,
                        DocumentJobRepository.SUBMITTED_FILE_FAILURE))
                .bind("retryEnabled", retryEnabled)
                .bind("requireIndex", requireIndex)
                .bind("projectId", projectId)
                .bind("userId", userId)
                .map((row, metadata) -> {
                    String jobStatus = row.get("job_status", String.class);
                    String failureStage = row.get("failure_stage", String.class);
                    String failureJson = row.get("failure_detail", String.class);
                    var detail = new ProjectDetailResponse(
                            row.get("id", Long.class).toString(), row.get("title", String.class),
                            ProjectStatus.valueOf(row.get("status", String.class)),
                            createdAt(row), utc(row, "presentation_at"),
                            jobStatus == null ? null : DocumentJobStatus.valueOf(jobStatus),
                            row.get("error_code", String.class),
                            initialGeneration(row), row.get("analysis_attempt", Long.class),
                            Boolean.TRUE.equals(row.get("can_retry", Boolean.class)),
                            Boolean.TRUE.equals(row.get("can_repair_files", Boolean.class)),
                            failureStage == null ? null : FailureStage.valueOf(failureStage),
                            failureJson == null ? null : objectMapper.readValue(failureJson, ProjectFailureDetail.class), null);
                    return progress(row, requireIndex, detail::withPreparationProgress);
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

    private static ProjectSearchResponse mapSummary(Row row, boolean fileIndexingEnabled) {
        Long pausedId = row.get("paused_id", Long.class);
        return new ProjectSearchResponse(
                row.get("id", Long.class).toString(),
                row.get("title", String.class),
                ProjectStatus.valueOf(row.get("status", String.class)),
                row.get("analysis_attempt", Long.class),
                createdAt(row), utc(row, "presentation_at"),
                Map.of(ProjectFileType.RFP, row.get("rfp", Long.class),
                        ProjectFileType.PROPOSAL, row.get("proposal", Long.class),
                        ProjectFileType.EXPECTED_QA, row.get("expected_qa", Long.class),
                        ProjectFileType.ADDITIONAL, row.get("additional", Long.class)),
                row.get("uploaded", Long.class), row.get("parsed", Long.class),
                row.get("embedded", Long.class), row.get("indexed", Long.class), fileIndexingEnabled,
                row.get("custom_job", UUID.class) != null,
                row.get("session_count", Long.class),
                Map.of(SessionMode.PRACTICE, row.get("practice_session_count", Long.class),
                        SessionMode.REAL, row.get("real_session_count", Long.class)),
                utc(row, "last_started_at"), mapScore(row, "latest"), mapScore(row, "previous"),
                mapScoringSession(row),
                pausedId == null ? null : new ProjectSearchResponse.PausedSession(pausedId.toString(),
                        row.get("paused_no", Long.class), SessionMode.valueOf(row.get("paused_mode", String.class)),
                        row.get("paused_elapsed_sec", Integer.class)), null);
    }

    private static ProjectSearchResponse.ScoringSession mapScoringSession(Row row) {
        Long id = row.get("scoring_id", Long.class);
        if (id == null) return null;
        return new ProjectSearchResponse.ScoringSession(id.toString(), row.get("scoring_no", Long.class),
                SessionMode.valueOf(row.get("scoring_mode", String.class)), row.get("scoring_progress", Integer.class));
    }

    private static ProjectSearchResponse.Score mapScore(Row row, String prefix) {
        Long id = row.get(prefix + "_id", Long.class);
        if (id == null) return null;
        return new ProjectSearchResponse.Score(id.toString(), row.get(prefix + "_no", Long.class),
                SessionMode.valueOf(row.get(prefix + "_mode", String.class)),
                new ProjectSearchResponse.Metrics(row.get(prefix + "_accuracy", BigDecimal.class),
                        row.get(prefix + "_logic", BigDecimal.class), row.get(prefix + "_persuasion", BigDecimal.class),
                        row.get(prefix + "_attitude", BigDecimal.class)),
                row.get(prefix + "_average", BigDecimal.class));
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
