package com.ptssam.backendapi.domain.projects.repository;

import com.ptssam.backendapi.domain.projects.dto.DocumentJobResponse;
import com.ptssam.backendapi.domain.projects.dto.DocumentJobResult;
import com.ptssam.backendapi.domain.projects.entity.DocumentJobStatus;
import com.ptssam.backendapi.domain.projects.entity.ProjectStatus;
import lombok.RequiredArgsConstructor;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.stereotype.Repository;
import reactor.core.publisher.Mono;

import java.util.UUID;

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

    public Mono<Long> lockProjectForJob(UUID jobId) {
        // /complete와 같은 순서로 프로젝트를 먼저 잠가 교차 잠금을 피한다.
        return database.sql("""
                SELECT p.id
                FROM project_document_jobs j
                JOIN projects p ON p.id = j.project_id AND p.deleted_at IS NULL
                JOIN users u ON u.id = p.user_id AND u.deleted_at IS NULL
                WHERE j.job_id = :jobId
                FOR NO KEY UPDATE OF p FOR SHARE OF u
                """)
                .bind("jobId", jobId).mapValue(Long.class).one();
    }

    public Mono<Boolean> finishJob(UUID jobId, DocumentJobResult result) {
        var update = database.sql("""
                UPDATE project_document_jobs
                SET status = :status, error_code = :errorCode
                WHERE job_id = :jobId
                  AND (status = 'DISPATCHED' OR (status = 'PENDING' AND dispatch_attempts > 0))
                """)
                .bind("jobId", jobId)
                .bind("status", result.status().name());
        update = result.errorCode() == null ? update.bindNull("errorCode", String.class)
                : update.bind("errorCode", result.errorCode());
        return update.fetch().rowsUpdated().map(count -> count == 1);
    }

    public Mono<DocumentJobResult> findResult(UUID jobId) {
        return database.sql("SELECT status, error_code FROM project_document_jobs WHERE job_id = :jobId")
                .bind("jobId", jobId)
                .map((row, metadata) -> new DocumentJobResult(
                        DocumentJobStatus.valueOf(row.get("status", String.class)), row.get("error_code", String.class)))
                .one();
    }

    public Mono<Boolean> finishProject(long projectId, ProjectStatus status) {
        return database.sql("""
                UPDATE projects SET status = CAST(:status AS project_status), updated_at = CURRENT_TIMESTAMP
                WHERE id = :projectId AND status = 'PROCESSING'
                """)
                .bind("projectId", projectId)
                .bind("status", status.name())
                .fetch().rowsUpdated().map(count -> count == 1);
    }
}
