package com.ptssam.backendapi.domain.sessions.repository;

import com.ptssam.backendapi.domain.sessions.dto.SessionConnectionConflict;
import com.ptssam.backendapi.domain.sessions.dto.SessionDisconnectCheckpoint;
import com.ptssam.backendapi.domain.projects.entity.ProjectStatus;
import com.ptssam.backendapi.domain.sessions.dto.SessionStartData;
import com.ptssam.backendapi.domain.sessions.dto.SessionResumeData;
import com.ptssam.backendapi.domain.sessions.dto.SessionReportRow;
import com.ptssam.backendapi.domain.sessions.entity.SessionMode;
import com.ptssam.backendapi.domain.sessions.entity.SessionStatus;
import lombok.RequiredArgsConstructor;
import io.r2dbc.spi.Row;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.stereotype.Repository;
import reactor.core.publisher.Mono;

import java.util.List;
import java.util.Optional;
import java.util.UUID;
import java.time.OffsetDateTime;

@Repository
@RequiredArgsConstructor
public class SessionRepository {

    private final DatabaseClient databaseClient;

    public record ProjectForSession(ProjectStatus status, Long initialSetId) {}

    public Mono<ProjectForSession> findOwnedProject(long projectId, long userId) {
        // 세션 저장이 끝날 때까지 프로젝트 상태 변경과 회원탈퇴를 막는다.
        return databaseClient.sql("""
                SELECT p.status::text AS status, p.initial_persona_set_id
                FROM projects p
                JOIN users u ON u.id = p.user_id AND u.deleted_at IS NULL
                WHERE p.id = :projectId AND p.user_id = :userId AND p.deleted_at IS NULL
                FOR SHARE OF p, u
                """)
                .bind("projectId", projectId)
                .bind("userId", userId)
                .map((row, metadata) -> new ProjectForSession(ProjectStatus.valueOf(row.get("status", String.class)),
                        row.get("initial_persona_set_id", Long.class)))
                .one();
    }

    // 회차 없음과 과거 회차의 구성 미기록(NULL)을 구분한다.
    public Mono<Optional<Long>> findSourceSet(long projectId, long userId, long sourceSessionId) {
        return databaseClient.sql("""
                SELECT persona_set_id FROM sessions
                WHERE id = :sessionId AND project_id = :projectId AND user_id = :userId
                FOR SHARE
                """)
                .bind("sessionId", sourceSessionId).bind("projectId", projectId).bind("userId", userId)
                .map((row, metadata) -> Optional.ofNullable(row.get("persona_set_id", Long.class))).one();
    }

    // 생성이 끝난 구성은 불변이므로 동시에 여러 세션이 공유 잠금을 잡을 수 있다.
    public Mono<Boolean> findSetReady(long projectId, long setId) {
        return databaseClient.sql("""
                SELECT EXISTS (SELECT 1 FROM persona_sets src JOIN persona_generation_jobs j USING (persona_set_id)
                               WHERE src.persona_set_id = COALESCE(s.generation_source_set_id, s.persona_set_id)
                                 AND src.project_id = s.project_id AND j.status = 'SUCCEEDED'
                               FOR SHARE OF j)
                FROM persona_sets s
                WHERE s.project_id = :projectId AND s.persona_set_id = :setId
                FOR SHARE OF s
                """)
                .bind("projectId", projectId).bind("setId", setId)
                .mapValue(Boolean.class).one();
    }

    public record SetMember(long id, boolean belongsToProject) {}

    public Mono<List<SetMember>> findMembers(long projectId, long setId) {
        // 다른 프로젝트의 구성원도 조회해 잘못 연결된 구성 전체를 거절한다.
        return databaseClient.sql("""
                SELECT p.persona_id, (p.project_id = :projectId) AS belongs_to_project
                FROM persona_set_members m JOIN personas p ON p.persona_id = m.persona_id
                WHERE m.persona_set_id = :setId
                ORDER BY m.display_order FOR SHARE OF m, p
                """)
                .bind("projectId", projectId).bind("setId", setId)
                .map((row, metadata) -> new SetMember(row.get("persona_id", Long.class),
                        row.get("belongs_to_project", Boolean.class)))
                .all().collectList();
    }

    public Mono<Void> insertParticipants(long sessionId, List<Long> participants) {
        return databaseClient.sql("""
                INSERT INTO session_personas (session_id, persona_id)
                SELECT :sessionId, unnest(CAST(:participants AS bigint[]))
                """)
                .bind("sessionId", sessionId).bind("participants", participants.toArray(Long[]::new))
                .fetch().rowsUpdated().then();
    }

    public Mono<Long> insert(long projectId, long userId, SessionMode mode, long setId) {
        return databaseClient.sql("""
                INSERT INTO sessions (project_id, user_id, status, mode, persona_set_id)
                VALUES (:projectId, :userId, CAST(:status AS session_status), CAST(:mode AS session_mode), :setId)
                RETURNING id
                """)
                .bind("projectId", projectId)
                .bind("userId", userId)
                .bind("status", SessionStatus.READY.name())
                .bind("mode", mode.name())
                .bind("setId", setId)
                .mapValue(Long.class)
                .one();
    }

    public Mono<SessionStatus> findOwnedSessionStatus(long sessionId, long userId, int authVersion) {
        return databaseClient.sql("""
                SELECT s.status::text
                FROM sessions s
                JOIN projects p ON p.id = s.project_id
                JOIN users u ON u.id = s.user_id AND u.deleted_at IS NULL
                WHERE s.id = :sessionId AND s.user_id = :userId
                  AND p.user_id = :userId AND p.deleted_at IS NULL AND u.auth_version = :authVersion
                """)
                .bind("sessionId", sessionId)
                .bind("userId", userId)
                .bind("authVersion", authVersion)
                .mapValue(String.class)
                .one()
                .map(SessionStatus::valueOf);
    }

    // 시작과 재개는 서비스에서 같은 사용자 행을 잠근 뒤 이 조건을 평가한다.
    private static final String BLOCKS_CONNECTION = """
                (blocker.status = 'IN_PROGRESS'
                 OR (project.deleted_at IS NULL AND blocker.status = 'PAUSED'
                     AND (ck.resume_until > statement_timestamp()
                          OR (s.status = 'READY' AND blocker.project_id = s.project_id))))
                """;

    private static final String NO_OTHER_BLOCKER = """
                AND NOT EXISTS (
                    SELECT 1 FROM sessions blocker
                    JOIN projects project ON project.id = blocker.project_id AND project.user_id = s.user_id
                    LEFT JOIN session_checkpoints ck ON ck.session_id = blocker.id
                    WHERE blocker.user_id = s.user_id AND blocker.id <> s.id AND
                """ + BLOCKS_CONNECTION + ")";

    public Mono<SessionConnectionConflict> findConnectionConflict(long sessionId, long userId, int authVersion) {
        return databaseClient.sql("""
                SELECT blocker.id::text AS session_id, project.id::text AS project_id, project.title,
                       CASE WHEN blocker.id = s.id THEN 'SAME_SESSION_IN_USE'
                            WHEN blocker.status = 'IN_PROGRESS' OR ck.resume_until > statement_timestamp()
                                THEN 'OTHER_SESSION_IN_USE'
                            ELSE 'OTHER_SESSION_PAUSED' END AS reason
                FROM sessions s
                JOIN users u ON u.id = s.user_id AND u.deleted_at IS NULL AND u.auth_version = :authVersion
                JOIN projects owner ON owner.id = s.project_id AND owner.user_id = u.id AND owner.deleted_at IS NULL
                JOIN sessions blocker ON blocker.user_id = u.id
                JOIN projects project ON project.id = blocker.project_id AND project.user_id = u.id
                LEFT JOIN session_checkpoints ck ON ck.session_id = blocker.id
                WHERE s.id = :sessionId AND u.id = :userId AND s.status IN ('READY','PAUSED','IN_PROGRESS') AND
                """ + BLOCKS_CONNECTION + """
                ORDER BY (s.id = blocker.id) DESC,
                         (blocker.status = 'IN_PROGRESS' OR COALESCE(ck.resume_until > statement_timestamp(), false)) DESC,
                         blocker.id DESC
                LIMIT 1
                """).bind("sessionId", sessionId).bind("userId", userId).bind("authVersion", authVersion)
                .map((row, meta) -> new SessionConnectionConflict(
                        SessionConnectionConflict.Reason.valueOf(row.get("reason", String.class)),
                        row.get("project_id", String.class), row.get("title", String.class), row.get("session_id", String.class)))
                .one();
    }

    public Mono<Boolean> cancel(long sessionId, long userId) {
        return databaseClient.sql("""
                WITH cancelled AS (
                    UPDATE sessions SET status = 'CANCELLED'
                    WHERE id = :sessionId AND user_id = :userId
                      AND (status IN ('READY', 'CANCELLED') OR (status = 'PAUSED' AND NOT EXISTS (
                        SELECT 1 FROM session_checkpoints ck WHERE ck.session_id = :sessionId
                          AND ck.resume_until > statement_timestamp())))
                    RETURNING id
                ), cleared AS (
                    DELETE FROM session_checkpoints c USING cancelled s WHERE c.session_id = s.id
                )
                SELECT EXISTS (SELECT 1 FROM cancelled)
                """).bind("sessionId", sessionId).bind("userId", userId).mapValue(Boolean.class).one();
    }

    public Mono<Boolean> cancelRelay(long sessionId, long userId, UUID resumeToken) {
        var query = databaseClient.sql("""
                WITH cancelled AS (
                    UPDATE sessions SET status = 'CANCELLED'
                    WHERE id = :id AND user_id = :user AND status = 'IN_PROGRESS'
                      AND (SELECT ck.resume_token FROM session_checkpoints ck WHERE ck.session_id = :id)
                          IS NOT DISTINCT FROM CAST(:token AS uuid)
                    RETURNING id
                ), cleared AS (
                    DELETE FROM session_checkpoints c USING cancelled s WHERE c.session_id = s.id
                ) SELECT EXISTS (SELECT 1 FROM cancelled)
                """).bind("id", sessionId).bind("user", userId);
        return (resumeToken == null ? query.bindNull("token", UUID.class) : query.bind("token", resumeToken))
                .mapValue(Boolean.class).one();
    }

    public Mono<Boolean> resetUnconnectedStart(long sessionId) {
        return databaseClient.sql("""
                UPDATE sessions SET status = 'READY', started_at = NULL
                WHERE id = :id AND status = 'IN_PROGRESS' AND ended_at IS NULL
                  AND NOT EXISTS (SELECT 1 FROM session_checkpoints WHERE session_id = :id)
                """).bind("id", sessionId).fetch().rowsUpdated().map(count -> count == 1);
    }

    public Mono<Boolean> hasInProgress(long userId) {
        return databaseClient.sql("""
                SELECT EXISTS (SELECT 1 FROM sessions WHERE user_id = :userId AND status = 'IN_PROGRESS')
                """)
                .bind("userId", userId)
                .mapValue(Boolean.class)
                .one();
    }

    // 활성 소유자의 회차 상태와 최신 평가 결과를 같은 DB 스냅샷에서 읽는다.
    public Mono<SessionReportRow> findOwnedReport(long sessionId, long userId, int authVersion) {
        return databaseClient.sql("""
                SELECT s.status::text AS session_status, j.status::text AS job_status,
                       r.report_version, r.report::text AS report_json, j.error_code,
                       CASE WHEN j.progress_attempt_no = j.attempt_no THEN j.progress_percent END AS progress_percent,
                       ARRAY(SELECT b.question_ref FROM session_question_bookmarks b
                             WHERE b.session_id = r.session_id ORDER BY b.question_ref) AS bookmarked_question_refs
                FROM sessions s
                JOIN projects p ON p.id = s.project_id AND p.user_id = s.user_id AND p.deleted_at IS NULL
                JOIN users u ON u.id = s.user_id AND u.deleted_at IS NULL AND u.auth_version = :authVersion
                LEFT JOIN evaluation_jobs j ON j.session_id = s.id
                LEFT JOIN session_reports r ON r.session_id = s.id AND s.status = 'EVALUATED' AND j.status = 'SUCCEEDED'
                WHERE s.id = :sessionId AND s.user_id = :userId
                """).bind("sessionId", sessionId).bind("userId", userId).bind("authVersion", authVersion)
                .map((row, metadata) -> new SessionReportRow(SessionStatus.valueOf(row.get("session_status", String.class)),
                        row.get("job_status", String.class), row.get("report_version", String.class),
                        row.get("report_json", String.class), row.get("error_code", String.class),
                        List.of(row.get("bookmarked_question_refs", String[].class)), row.get("progress_percent", Integer.class)))
                .one();
    }

    public Mono<SessionStartData> start(long sessionId, long userId, int authVersion) {
        // READY를 획득한 요청에만 저장된 회차 정보와 실제 참여자를 구성 순서대로 반환한다.
        // 사용자 잠금을 획득한 뒤 실행한 UPDATE 시각으로 회차 순서를 정한다.
        return databaseClient.sql("""
                WITH selected AS (
                    UPDATE sessions s
                    SET status = 'IN_PROGRESS', started_at = statement_timestamp()
                    FROM projects p, users u
                    WHERE s.id = :sessionId AND s.user_id = :userId AND s.status = 'READY'
                      AND s.persona_set_id IS NOT NULL
                      AND p.id = s.project_id AND p.user_id = :userId AND p.deleted_at IS NULL
                      AND u.id = :userId AND u.auth_version = :authVersion
                """ + NO_OTHER_BLOCKER + """

                    RETURNING s.id, s.project_id, s.user_id, s.mode, s.persona_set_id, s.started_at
                )
                """ + CONNECTION_DATA)
                .bind("sessionId", sessionId)
                .bind("userId", userId)
                .bind("authVersion", authVersion)
                .map((row, metadata) -> startData(row)).one();
    }

    // 일시정지 회차는 AI 확인 전까지 PAUSED로 유지하고 한 연결만 복원을 시도한다.
    public Mono<SessionResumeData> claimResume(long sessionId, long userId, int authVersion, long leaseMillis) {
        return databaseClient.sql("""
                WITH claimed AS (
                    UPDATE session_checkpoints c
                    SET resume_token = gen_random_uuid(),
                        resume_until = statement_timestamp() + :leaseMillis * interval '1 millisecond'
                    FROM sessions s, projects p, users u
                    WHERE c.session_id = s.id AND s.id = :sessionId
                      AND s.user_id = :userId AND s.status = 'PAUSED'
                      AND (c.resume_until IS NULL OR c.resume_until <= statement_timestamp())
                      AND p.id = s.project_id AND p.user_id = :userId AND p.deleted_at IS NULL
                      AND u.id = :userId AND u.auth_version = :authVersion
                """ + NO_OTHER_BLOCKER + """

                    RETURNING c.*
                ), selected AS (
                    SELECT s.*, c.resume_token, c.resume_until, c.schema_version, c.revision,
                           c.snapshot::text AS snapshot_json
                    FROM sessions s JOIN claimed c ON c.session_id = s.id
                )
                """ + CONNECTION_DATA)
                .bind("sessionId", sessionId)
                .bind("userId", userId)
                .bind("authVersion", authVersion)
                .bind("leaseMillis", leaseMillis)
                .map((row, metadata) -> new SessionResumeData(startData(row), row.get("resume_token", UUID.class),
                        row.get("schema_version", Integer.class), row.get("revision", Long.class),
                        row.get("snapshot_json", String.class), row.get("resume_until", OffsetDateTime.class))).one();
    }

    // 최초 접속과 재접속은 기존 회차 번호 및 참여자 순서를 같은 방식으로 계산한다.
    private static final String CONNECTION_DATA = """
                SELECT s.*, s.id::text AS session_id, s.project_id::text AS project_ref, s.mode::text AS mode_code,
                       s.persona_set_id::text AS persona_set_ref, roster.participant_ids, roster.valid,
                       1 + (
                           SELECT count(*) FROM sessions prior
                           WHERE prior.project_id = s.project_id AND prior.user_id = s.user_id AND prior.mode = s.mode
                             AND prior.status <> 'CANCELLED' AND prior.started_at IS NOT NULL
                             AND (prior.started_at, prior.id) < (s.started_at, s.id)
                       ) AS round_no
                FROM selected s
                CROSS JOIN LATERAL (
                    SELECT array_agg(sp.persona_id::text ORDER BY m.display_order) AS participant_ids,
                           bool_and(m.persona_id IS NOT NULL) AS valid
                    FROM session_personas sp
                    LEFT JOIN persona_set_members m ON m.persona_set_id = s.persona_set_id
                                                   AND m.persona_id = sp.persona_id
                    WHERE sp.session_id = s.id
                ) roster
                """;

    private static SessionStartData startData(Row row) {
        if (!Boolean.TRUE.equals(row.get("valid", Boolean.class))) {
            throw new IllegalStateException("회차 참여 명단이 구성과 일치하지 않습니다.");
        }
        return new SessionStartData(row.get("session_id", String.class), row.get("project_ref", String.class),
                SessionMode.valueOf(row.get("mode_code", String.class)), row.get("round_no", Long.class),
                row.get("persona_set_ref", String.class), List.of(row.get("participant_ids", String[].class)));
    }

    // 회차 상태와 체크포인트를 함께 저장해 둘 중 하나만 반영되는 일을 막는다.
    public Mono<Boolean> pause(long sessionId, int schemaVersion, String snapshotJson) {
        return databaseClient.sql("""
                WITH paused AS (
                    UPDATE sessions SET status = 'PAUSED'
                    WHERE id = :sessionId AND status = 'IN_PROGRESS'
                    RETURNING id
                )
                INSERT INTO session_checkpoints (session_id, schema_version, revision, snapshot)
                SELECT id, :schemaVersion, 1, CAST(:snapshot AS jsonb) FROM paused
                ON CONFLICT (session_id) DO UPDATE
                SET schema_version = EXCLUDED.schema_version, revision = session_checkpoints.revision + 1,
                    snapshot = EXCLUDED.snapshot, saved_at = CURRENT_TIMESTAMP, resume_token = NULL, resume_until = NULL
                """).bind("sessionId", sessionId).bind("schemaVersion", schemaVersion).bind("snapshot", snapshotJson)
                .fetch().rowsUpdated().map(count -> count == 1);
    }

    public Mono<Boolean> confirmResume(long sessionId, long userId, int authVersion, UUID token) {
        return databaseClient.sql("""
                UPDATE sessions s SET status = 'IN_PROGRESS'
                FROM session_checkpoints c, users u, projects p
                WHERE s.id = :sessionId AND s.status = 'PAUSED' AND c.session_id = s.id
                  AND c.resume_token = :token AND c.resume_until > statement_timestamp()
                  AND s.user_id = :userId AND u.id = :userId AND u.auth_version = :authVersion
                  AND p.id = s.project_id AND p.user_id = :userId AND p.deleted_at IS NULL
                """ + NO_OTHER_BLOCKER).bind("sessionId", sessionId).bind("userId", userId).bind("authVersion", authVersion)
                .bind("token", token).fetch().rowsUpdated().map(count -> count == 1);
    }

    // 복원 실패나 재접속 뒤 연결 유실은 기존 저장본으로 다시 이어 갈 수 있게 한다.
    public Mono<Void> releaseResume(long sessionId, UUID token,
                                    SessionDisconnectCheckpoint checkpoint) {
        return databaseClient.sql("""
                WITH released AS (
                    UPDATE sessions s SET status = 'PAUSED'
                    FROM session_checkpoints c
                    WHERE s.id = :sessionId AND s.status IN ('PAUSED', 'IN_PROGRESS')
                      AND c.session_id = s.id AND c.resume_token = :token
                    RETURNING s.id
                )
                UPDATE session_checkpoints c SET resume_token = NULL, resume_until = NULL,
                """ + SAVE_ACTIVE_ELAPSED + """

                FROM released r WHERE c.session_id = r.id AND c.resume_token = :token
                """).bind("sessionId", sessionId).bind("token", token)
                .bind("activeElapsedMillis", checkpoint.activeElapsedMillis())
                .bind("lastDeliveredTurnId", nullableTurnId(checkpoint)).fetch().rowsUpdated().then();
    }

    // 진행 중인 회차의 실제 참여 위원 질문만 AI 초기화에 사용한다.
    public Mono<String> findStartQuestions(long sessionId) {
        return databaseClient.sql("""
                SELECT COALESCE(jsonb_agg(jsonb_build_object(
                    'questionId', q.id::text,
                    'personaId', q.persona_id::text,
                    'text', q.question_text,
                    'priority', q.priority,
                    'metadata', q.metadata
                ) ORDER BY q.persona_id, q.id) FILTER (WHERE q.id IS NOT NULL), '[]'::jsonb)::text
                FROM sessions s
                JOIN projects p ON p.id = s.project_id AND p.user_id = s.user_id AND p.deleted_at IS NULL
                JOIN users u ON u.id = s.user_id AND u.deleted_at IS NULL
                LEFT JOIN session_personas sp ON sp.session_id = s.id
                LEFT JOIN personas person ON person.persona_id = sp.persona_id AND person.project_id = p.id
                LEFT JOIN prepared_questions q ON q.persona_id = person.persona_id
                WHERE s.id = :sessionId AND s.status = 'IN_PROGRESS'
                GROUP BY s.id
                """).bind("sessionId", sessionId).mapValue(String.class).one();
    }

    // 회차 중 AI가 생성한 동적 꼬리질문을 questions 테이블에 멱등 저장한다.
    public Mono<Long> addSessionQuestion(long sessionId, long personaId, String questionText, int priority,
                                         String metadataJson, String questionRef) {
        return databaseClient.sql("""
                WITH valid_participant AS (
                    SELECT sp.persona_id
                    FROM sessions s
                    JOIN projects p ON p.id = s.project_id AND p.user_id = s.user_id AND p.deleted_at IS NULL
                    JOIN users u ON u.id = s.user_id AND u.deleted_at IS NULL
                    JOIN session_personas sp ON sp.session_id = s.id AND sp.persona_id = :personaId
                    WHERE s.id = :sessionId AND s.status IN ('IN_PROGRESS', 'PAUSED', 'EVALUATING')
                ),
                existing AS (
                    SELECT q.id
                    FROM questions q
                    JOIN valid_participant vp ON vp.persona_id = q.persona_id
                    WHERE :questionRef IS NOT NULL AND q.metadata->>'questionRef' = :questionRef
                      AND (q.session_id = :sessionId OR
                           (q.session_id IS NULL AND q.metadata->>'sessionId' = CAST(:sessionId AS text)))
                    ORDER BY q.id
                    LIMIT 1
                ),
                inserted AS (
                    INSERT INTO questions (session_id, persona_id, question_text, priority, metadata)
                    SELECT :sessionId, vp.persona_id, :questionText, :priority, CAST(:metadata AS jsonb)
                    FROM valid_participant vp
                    WHERE NOT EXISTS (SELECT 1 FROM existing)
                    RETURNING id
                )
                SELECT id FROM existing
                UNION ALL
                SELECT id FROM inserted
                LIMIT 1
                """)
                .bind("sessionId", sessionId)
                .bind("personaId", personaId)
                .bind("questionText", questionText)
                .bind("priority", priority)
                .bind("metadata", metadataJson)
                .bind("questionRef", questionRef != null ? questionRef : io.r2dbc.spi.Parameters.in(io.r2dbc.spi.R2dbcType.VARCHAR))
                .mapValue(Long.class).one();
    }

    // 정상 종료를 반영한 회차만 평가 큐에 넣는다. 상태 전환과 작업 등록은 같은 SQL에서 끝낸다.
    public Mono<Void> endAndQueueEvaluation(long sessionId) {
        return databaseClient.sql("""
                WITH ended AS (
                    UPDATE sessions
                    SET status = 'EVALUATING', ended_at = CURRENT_TIMESTAMP
                    WHERE id = :sessionId AND status = 'IN_PROGRESS'
                    RETURNING id
                )
                INSERT INTO evaluation_jobs (session_id)
                SELECT id FROM ended
                ON CONFLICT (session_id) DO NOTHING
                """)
                .bind("sessionId", sessionId)
                .fetch().rowsUpdated()
                .then();
    }

    public Mono<Boolean> saveCheckpoint(long sessionId, UUID token, String snapshot) {
        var query = databaseClient.sql("""
                INSERT INTO session_checkpoints (session_id, schema_version, revision, snapshot)
                SELECT id, 1, 1, CAST(:snapshot AS jsonb) FROM sessions
                WHERE id = :id AND status = 'IN_PROGRESS' FOR UPDATE
                ON CONFLICT (session_id) DO UPDATE SET revision = session_checkpoints.revision + 1,
                    snapshot = EXCLUDED.snapshot, saved_at = CURRENT_TIMESTAMP
                WHERE session_checkpoints.resume_token IS NOT DISTINCT FROM CAST(:token AS uuid)
                """).bind("id", sessionId).bind("snapshot", snapshot);
        return (token == null ? query.bindNull("token", UUID.class) : query.bind("token", token))
                .fetch().rowsUpdated().map(count -> count == 1);
    }

    public Mono<Void> endLostCheckpoint(long sessionId, UUID token) {
        return databaseClient.sql("""
                UPDATE sessions s SET status = 'ENDED', ended_at = CURRENT_TIMESTAMP
                FROM session_checkpoints c WHERE s.id = :id AND c.session_id = s.id
                  AND s.status = 'PAUSED' AND c.resume_token = :token AND c.resume_until > statement_timestamp()
                """).bind("id", sessionId).bind("token", token).fetch().rowsUpdated().then();
    }

    // 세션 상태와 시간을 한 문장에서 확정하고, 이미 다른 연결이 소유한 체크포인트는 건드리지 않는다.
    private static final String SAVE_ACTIVE_ELAPSED = """
                snapshot = (CASE WHEN :activeElapsedMillis > COALESCE(
                    CASE WHEN jsonb_typeof(c.snapshot->'activeElapsedMs') = 'number'
                         THEN (c.snapshot->>'activeElapsedMs')::numeric END, 0)
                    THEN jsonb_set(c.snapshot, '{activeElapsedMs}', to_jsonb(CAST(:activeElapsedMillis AS bigint)))
                    ELSE c.snapshot END) ||
                    CASE WHEN CAST(:lastDeliveredTurnId AS text) IS NULL THEN '{}'::jsonb
                         ELSE jsonb_build_object('lastDeliveredTurnId', CAST(:lastDeliveredTurnId AS text)) END
                """;

    private static Object nullableTurnId(SessionDisconnectCheckpoint checkpoint) {
        return checkpoint.lastDeliveredTurnId() != null ? checkpoint.lastDeliveredTurnId()
                : io.r2dbc.spi.Parameters.in(io.r2dbc.spi.R2dbcType.VARCHAR);
    }

    public Mono<Void> disconnectInitial(long sessionId,
                                         SessionDisconnectCheckpoint checkpoint) {
        return databaseClient.sql("""
                WITH disconnected AS (
                    UPDATE sessions SET status = CASE WHEN EXISTS (
                        SELECT 1 FROM session_checkpoints WHERE session_id = :id
                    ) THEN 'PAUSED'::session_status ELSE 'ENDED'::session_status END,
                    ended_at = CASE WHEN EXISTS (SELECT 1 FROM session_checkpoints WHERE session_id = :id)
                                    THEN NULL ELSE CURRENT_TIMESTAMP END
                    WHERE id = :id AND status = 'IN_PROGRESS' AND NOT EXISTS (
                        SELECT 1 FROM session_checkpoints WHERE session_id = :id AND resume_token IS NOT NULL
                    )
                    RETURNING id
                )
                UPDATE session_checkpoints c SET
                """ + SAVE_ACTIVE_ELAPSED + """

                FROM disconnected d WHERE c.session_id = d.id AND c.resume_token IS NULL
                """).bind("id", sessionId).bind("activeElapsedMillis", checkpoint.activeElapsedMillis())
                .bind("lastDeliveredTurnId", nullableTurnId(checkpoint)).fetch().rowsUpdated().then();
    }

    public Mono<Void> end(long sessionId) {
        return databaseClient.sql("""
                UPDATE sessions
                SET status = 'ENDED', ended_at = CURRENT_TIMESTAMP
                WHERE id = :sessionId AND status = 'IN_PROGRESS'
                """)
                .bind("sessionId", sessionId)
                .fetch().rowsUpdated()
                .then();
    }
}
