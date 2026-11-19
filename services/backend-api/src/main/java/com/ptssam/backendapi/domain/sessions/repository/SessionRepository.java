package com.ptssam.backendapi.domain.sessions.repository;

import com.ptssam.backendapi.domain.projects.entity.ProjectStatus;
import com.ptssam.backendapi.domain.sessions.entity.SessionMode;
import com.ptssam.backendapi.domain.sessions.entity.SessionStatus;
import lombok.RequiredArgsConstructor;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.stereotype.Repository;
import reactor.core.publisher.Mono;

@Repository
@RequiredArgsConstructor
public class SessionRepository {

    private final DatabaseClient databaseClient;

    public Mono<ProjectStatus> findOwnedProjectStatus(long projectId, long userId) {
        // 세션 저장이 끝날 때까지 프로젝트 상태 변경과 회원탈퇴를 막는다.
        return databaseClient.sql("""
                SELECT p.status::text
                FROM projects p
                JOIN users u ON u.id = p.user_id AND u.deleted_at IS NULL
                WHERE p.id = :projectId AND p.user_id = :userId AND p.deleted_at IS NULL
                FOR SHARE OF p, u
                """)
                .bind("projectId", projectId)
                .bind("userId", userId)
                .mapValue(String.class)
                .one()
                .map(ProjectStatus::valueOf);
    }

    public Mono<Long> insert(long projectId, long userId, SessionMode mode) {
        return databaseClient.sql("""
                INSERT INTO sessions (project_id, user_id, status, mode)
                VALUES (:projectId, :userId, CAST(:status AS session_status), CAST(:mode AS session_mode))
                RETURNING id
                """)
                .bind("projectId", projectId)
                .bind("userId", userId)
                .bind("status", SessionStatus.READY.name())
                .bind("mode", mode.name())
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

    public Mono<Boolean> start(long sessionId, long userId, int authVersion) {
        // READY 조건을 UPDATE에 넣어 티켓이 여러 장이어도 AI 연결은 하나만 열게 한다.
        return databaseClient.sql("""
                UPDATE sessions s
                SET status = 'IN_PROGRESS', started_at = CURRENT_TIMESTAMP
                FROM projects p, users u
                WHERE s.id = :sessionId AND s.user_id = :userId AND s.status = 'READY'
                  AND p.id = s.project_id AND p.user_id = :userId AND p.deleted_at IS NULL
                  AND u.id = :userId AND u.auth_version = :authVersion
                """)
                .bind("sessionId", sessionId)
                .bind("userId", userId)
                .bind("authVersion", authVersion)
                .fetch().rowsUpdated()
                .map(count -> count == 1);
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
