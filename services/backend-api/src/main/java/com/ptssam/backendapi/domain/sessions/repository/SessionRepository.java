package com.ptssam.backendapi.domain.sessions.repository;

import com.ptssam.backendapi.domain.projects.entity.ProjectStatus;
import com.ptssam.backendapi.domain.sessions.dto.SessionStartData;
import com.ptssam.backendapi.domain.sessions.entity.SessionMode;
import com.ptssam.backendapi.domain.sessions.entity.SessionStatus;
import lombok.RequiredArgsConstructor;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.stereotype.Repository;
import reactor.core.publisher.Mono;

import java.util.List;
import java.util.Optional;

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

    public Mono<Boolean> hasInProgress(long userId) {
        return databaseClient.sql("""
                SELECT EXISTS (SELECT 1 FROM sessions WHERE user_id = :userId AND status = 'IN_PROGRESS')
                """)
                .bind("userId", userId)
                .mapValue(Boolean.class)
                .one();
    }

    public Mono<SessionStartData> start(long sessionId, long userId, int authVersion) {
        // READY를 획득한 요청에만 저장된 회차 정보와 실제 참여자를 구성 순서대로 반환한다.
        // 사용자 잠금을 획득한 뒤 실행한 UPDATE 시각으로 회차 순서를 정한다.
        return databaseClient.sql("""
                WITH started AS (
                    UPDATE sessions s
                    SET status = 'IN_PROGRESS', started_at = statement_timestamp()
                    FROM projects p, users u
                    WHERE s.id = :sessionId AND s.user_id = :userId AND s.status = 'READY'
                      AND s.persona_set_id IS NOT NULL
                      AND p.id = s.project_id AND p.user_id = :userId AND p.deleted_at IS NULL
                      AND u.id = :userId AND u.auth_version = :authVersion
                    RETURNING s.id, s.project_id, s.user_id, s.mode, s.persona_set_id, s.started_at
                )
                SELECT s.id::text AS session_id, s.project_id::text AS project_id, s.mode::text AS mode,
                       s.persona_set_id::text AS persona_set_id, roster.participant_ids, roster.valid,
                       1 + (
                           SELECT count(*) FROM sessions prior
                           WHERE prior.project_id = s.project_id AND prior.user_id = s.user_id AND prior.mode = s.mode
                             AND prior.started_at IS NOT NULL
                             AND (prior.started_at, prior.id) < (s.started_at, s.id)
                       ) AS round_no
                FROM started s
                CROSS JOIN LATERAL (
                    SELECT array_agg(sp.persona_id::text ORDER BY m.display_order) AS participant_ids,
                           bool_and(m.persona_id IS NOT NULL) AS valid
                    FROM session_personas sp
                    LEFT JOIN persona_set_members m ON m.persona_set_id = s.persona_set_id
                                                   AND m.persona_id = sp.persona_id
                    WHERE sp.session_id = s.id
                ) roster
                """)
                .bind("sessionId", sessionId)
                .bind("userId", userId)
                .bind("authVersion", authVersion)
                .map((row, metadata) -> {
                    // 명단이 깨진 회차는 잘못된 위원으로 시작하지 않도록 롤백한다.
                    if (!Boolean.TRUE.equals(row.get("valid", Boolean.class))) {
                        throw new IllegalStateException("회차 참여 명단이 구성과 일치하지 않습니다.");
                    }
                    return new SessionStartData(row.get("session_id", String.class),
                            row.get("project_id", String.class), SessionMode.valueOf(row.get("mode", String.class)),
                            row.get("round_no", Long.class),
                            row.get("persona_set_id", String.class),
                            List.of(row.get("participant_ids", String[].class)));
                }).one();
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
                LEFT JOIN questions q ON q.persona_id = person.persona_id AND q.priority <> 0
                WHERE s.id = :sessionId AND s.status = 'IN_PROGRESS'
                GROUP BY s.id
                """).bind("sessionId", sessionId).mapValue(String.class).one();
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
