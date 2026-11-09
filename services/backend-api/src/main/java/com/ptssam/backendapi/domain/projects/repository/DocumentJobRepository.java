package com.ptssam.backendapi.domain.projects.repository;

import com.ptssam.backendapi.domain.projects.dto.DocumentJobResponse;
import com.ptssam.backendapi.domain.projects.entity.DocumentJobStatus;
import com.ptssam.backendapi.domain.projects.entity.ProjectStatus;
import lombok.RequiredArgsConstructor;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.stereotype.Repository;
import reactor.core.publisher.Mono;

@Repository
@RequiredArgsConstructor
public class DocumentJobRepository {

    private final DatabaseClient database;

    public Mono<DocumentJobResponse> findOwned(long projectId, long userId) {
        return database.sql("""
                SELECT p.status::text AS project_status, j.status AS job_status, j.error_code
                FROM projects p
                JOIN users u ON u.id = p.user_id AND u.deleted_at IS NULL
                LEFT JOIN project_document_jobs j ON j.project_id = p.id
                WHERE p.id = :projectId AND p.user_id = :userId AND p.deleted_at IS NULL
                """)
                .bind("projectId", projectId)
                .bind("userId", userId)
                .map((row, metadata) -> {
                    String status = row.get("job_status", String.class);
                    return new DocumentJobResponse(ProjectStatus.valueOf(row.get("project_status", String.class)),
                            status == null ? null : DocumentJobStatus.valueOf(status),
                            row.get("error_code", String.class));
                }).one();
    }
}
