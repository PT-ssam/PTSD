package com.ptssam.backendapi.domain.projects.repository;


import com.ptssam.backendapi.domain.projects.dto.ProjectSearchResponse;
import com.ptssam.backendapi.domain.projects.entity.ProjectStatus;
import lombok.RequiredArgsConstructor;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.stereotype.Repository;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.time.format.DateTimeFormatter;

@Repository
@RequiredArgsConstructor
public class ProjectRepository {

    private final DatabaseClient databaseClient;

    public Mono<Long> insert(long userId, String title) {
        // 활성 사용자만 생성할 수 있고, 저장 중에는 해당 계정의 탈퇴 갱신을 막는다.
        return databaseClient.sql("""
                INSERT INTO projects (user_id, title)
                SELECT id, :title
                FROM users
                WHERE id = :userId AND deleted_at IS NULL
                FOR SHARE
                RETURNING id
                """)
                .bind("userId", userId)
                .bind("title", title)
                .mapValue(Long.class)
                .one();
    }

    // 업로드 상태 조회용
    // 오직 상태 조회만 함(현재 업로드 중인지, 다되었는지)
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

    public Mono<ProjectStatus> startProcessing(long projectId) {
        return databaseClient.sql("""
            UPDATE projects
            SET status = 'PROCESSING', updated_at = CURRENT_TIMESTAMP
            WHERE id = :projectId AND status = 'UPLOADING'
              AND 3 = (
                  SELECT COUNT(*)
                  FROM project_files
                  WHERE project_id = :projectId AND status = 'UPLOADED'
                    AND file_type IN ('RFP', 'PROPOSAL', 'EXPECTED_QA')
              )
              AND NOT EXISTS (
                  SELECT 1
                  FROM project_files
                  WHERE project_id = :projectId AND status = 'UPLOADING'
              )
            RETURNING status::text
            """)
                .bind("projectId", projectId)
                .mapValue(String.class)
                .one()
                .map(ProjectStatus::valueOf);
    }

    public Flux<ProjectSearchResponse> findAllOwned(long userId) {
        return databaseClient.sql("""
            SELECT p.id, p.title, p.status::text AS status, p.created_at
            FROM projects p
            JOIN users u ON u.id = p.user_id AND u.deleted_at IS NULL
            WHERE p.user_id = :userId AND p.deleted_at IS NULL
            ORDER BY p.created_at DESC, p.id DESC
            """)
                .bind("userId", userId)
                .map((row, metadata) -> new ProjectSearchResponse(
                        row.get("id", Long.class).toString(),
                        row.get("title", String.class),
                        ProjectStatus.valueOf(row.get("status", String.class)),
                        row.get("created_at", OffsetDateTime.class)
                                .withOffsetSameInstant(ZoneOffset.UTC)
                                .format(DateTimeFormatter.ISO_OFFSET_DATE_TIME)))
                .all();
    }
}
