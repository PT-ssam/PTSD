package com.ptssam.backendapi.domain.projects.repository;

import lombok.RequiredArgsConstructor;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.stereotype.Repository;
import reactor.core.publisher.Mono;

import java.util.UUID;

@Repository
@RequiredArgsConstructor
public class FileEmbeddingJobRepository {
    private final DatabaseClient database;

    private static final String FILES = """
            project_files f
            JOIN projects p ON p.id = f.project_id AND p.deleted_at IS NULL
            JOIN users u ON u.id = p.user_id AND u.deleted_at IS NULL
            """;
    private static final String ACTIVE_FILE = "f.id = j.file_id AND f.status = 'UPLOADED' AND f.deleted_at IS NULL";

    public Mono<Void> enqueueForParsingJob(UUID parsingJobId) {
        return database.sql("""
                INSERT INTO project_file_embedding_jobs (file_id)
                SELECT j.file_id FROM project_file_parsing_jobs j, %s
                WHERE %s AND j.job_id = :job AND j.status = 'SUCCEEDED'
                ON CONFLICT (file_id) DO NOTHING
                """.formatted(FILES, ACTIVE_FILE))
                .bind("job", parsingJobId).fetch().rowsUpdated().then();
    }
}
