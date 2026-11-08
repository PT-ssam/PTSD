package com.ptssam.backendapi.domain.sessions.repository;

import com.ptssam.backendapi.domain.projects.entity.ProjectStatus;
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
        // 세션 저장이 끝날 때까지 프로젝트 상태 변경과 삭제를 막는다.
        return databaseClient.sql("""
                SELECT status::text
                FROM projects
                WHERE id = :projectId AND user_id = :userId AND deleted_at IS NULL
                FOR SHARE
                """)
                .bind("projectId", projectId)
                .bind("userId", userId)
                .mapValue(String.class)
                .one()
                .map(ProjectStatus::valueOf);
    }

    public Mono<Long> insert(long projectId, long userId) {
        return databaseClient.sql("""
                INSERT INTO sessions (project_id, user_id, status)
                VALUES (:projectId, :userId, CAST(:status AS session_status))
                RETURNING id
                """)
                .bind("projectId", projectId)
                .bind("userId", userId)
                .bind("status", SessionStatus.READY.name())
                .mapValue(Long.class)
                .one();
    }

    public Mono<SessionStatus> findOwnedSessionStatus(long sessionId, long userId) {
        return databaseClient.sql("""
                SELECT s.status::text
                FROM sessions s
                JOIN projects p ON p.id = s.project_id
                WHERE s.id = :sessionId AND s.user_id = :userId
                  AND p.user_id = :userId AND p.deleted_at IS NULL
                """)
                .bind("sessionId", sessionId)
                .bind("userId", userId)
                .mapValue(String.class)
                .one()
                .map(SessionStatus::valueOf);
    }
}
