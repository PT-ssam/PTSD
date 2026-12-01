package com.ptssam.backendapi.domain.admin.repository;

import com.ptssam.backendapi.domain.admin.dto.AdminDtos.AdminFailedJobItem;
import com.ptssam.backendapi.domain.admin.dto.AdminDtos.AdminProjectItem;
import com.ptssam.backendapi.domain.admin.dto.AdminDtos.AdminUserItem;
import com.ptssam.backendapi.domain.user.entity.UserRole;
import io.r2dbc.spi.Row;
import lombok.RequiredArgsConstructor;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.stereotype.Repository;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

import java.time.OffsetDateTime;
import java.util.LinkedHashMap;
import java.util.Map;

@Repository
@RequiredArgsConstructor
public class AdminRepository {

    private final DatabaseClient databaseClient;

    public Flux<AdminUserItem> findAllActiveUsers() {
        return databaseClient.sql("""
                SELECT u.id, u.email, u.name, CAST(u.role AS text) AS role,
                       d.name AS department, p.name AS position, u.created_at
                FROM users u
                LEFT JOIN job_positions p ON p.id = u.job_position_id
                LEFT JOIN departments d ON d.id = p.department_id
                WHERE u.deleted_at IS NULL
                ORDER BY (CASE WHEN u.role = 'ADMIN' THEN 0 ELSE 1 END), u.created_at DESC, u.id DESC
                """)
                .map((row, meta) -> mapUser(row))
                .all();
    }

    public Mono<Boolean> existsActiveEmail(String email) {
        return databaseClient.sql("""
                SELECT EXISTS (
                    SELECT 1 FROM users WHERE lower(email) = lower(:email) AND deleted_at IS NULL
                )
                """)
                .bind("email", email)
                .mapValue(Boolean.class)
                .one();
    }

    public Mono<AdminUserItem> insertUser(String email, String passwordHash, String name, UserRole role) {
        return databaseClient.sql("""
                INSERT INTO users (email, password, name, role)
                VALUES (:email, :password, :name, CAST(:role AS user_role))
                RETURNING id, email, name, CAST(role AS text) AS role,
                          NULL::text AS department, NULL::text AS position, created_at
                """)
                .bind("email", email)
                .bind("password", passwordHash)
                .bind("name", name)
                .bind("role", role.name())
                .map((row, meta) -> mapUser(row))
                .one();
    }

    public Mono<AdminUserItem> updateUserRole(long userId, UserRole role) {
        return databaseClient.sql("""
                WITH updated AS (
                    UPDATE users
                    SET role = CAST(:role AS user_role),
                        auth_version = auth_version + 1,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = :id AND deleted_at IS NULL
                    RETURNING id, email, name, role, job_position_id, created_at
                )
                SELECT u.id, u.email, u.name, CAST(u.role AS text) AS role,
                       d.name AS department, p.name AS position, u.created_at
                FROM updated u
                LEFT JOIN job_positions p ON p.id = u.job_position_id
                LEFT JOIN departments d ON d.id = p.department_id
                """)
                .bind("id", userId)
                .bind("role", role.name())
                .map((row, meta) -> mapUser(row))
                .one();
    }

    public Mono<Long> resetPassword(long userId, String passwordHash) {
        return databaseClient.sql("""
                UPDATE users
                SET password = :password,
                    auth_version = auth_version + 1,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = :id AND deleted_at IS NULL
                """)
                .bind("id", userId)
                .bind("password", passwordHash)
                .fetch()
                .rowsUpdated();
    }

    public Mono<Long> softDeleteUser(long userId) {
        return databaseClient.sql("""
                UPDATE users
                SET deleted_at = CURRENT_TIMESTAMP,
                    auth_version = auth_version + 1,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = :id AND deleted_at IS NULL
                """)
                .bind("id", userId)
                .fetch()
                .rowsUpdated();
    }

    private static final long ADMIN_MUTATION_LOCK_KEY = 265001L;

    public Mono<Void> lockAdminMutation() {
        return databaseClient.sql("SELECT pg_advisory_xact_lock(:key)")
                .bind("key", ADMIN_MUTATION_LOCK_KEY)
                .fetch()
                .rowsUpdated()
                .then();
    }

    public Mono<Boolean> isActiveAdmin(long userId, int authVersion) {
        return databaseClient.sql("""
                SELECT EXISTS (
                    SELECT 1 FROM users
                    WHERE id = :id AND auth_version = :authVersion
                      AND role = 'ADMIN' AND deleted_at IS NULL
                )
                """)
                .bind("id", userId)
                .bind("authVersion", authVersion)
                .mapValue(Boolean.class)
                .one()
                .defaultIfEmpty(false);
    }

    public Flux<Long> lockActiveAdminIds() {
        return databaseClient.sql("""
                SELECT id FROM users
                WHERE deleted_at IS NULL AND role = 'ADMIN'
                ORDER BY id
                FOR UPDATE
                """)
                .mapValue(Long.class)
                .all();
    }

    public Mono<Long> countActiveUsers() {
        return countQuery("SELECT COUNT(*) FROM users WHERE deleted_at IS NULL");
    }

    public Mono<Long> countActiveAdmins() {
        return countQuery("SELECT COUNT(*) FROM users WHERE deleted_at IS NULL AND role = 'ADMIN'");
    }

    public Mono<Map<String, Long>> countProjectsByStatus() {
        return groupCountQuery("""
                SELECT CAST(p.status AS text) AS k, COUNT(*) AS c
                FROM projects p
                JOIN users u ON u.id = p.user_id
                WHERE p.deleted_at IS NULL AND u.deleted_at IS NULL
                GROUP BY p.status
                """);
    }

    public Mono<Map<String, Long>> countSessionsByStatus() {
        return groupCountQuery("""
                SELECT CAST(s.status AS text) AS k, COUNT(*) AS c
                FROM sessions s
                JOIN projects p ON p.id = s.project_id
                JOIN users u ON u.id = p.user_id
                WHERE p.deleted_at IS NULL AND u.deleted_at IS NULL
                GROUP BY s.status
                """);
    }

    public Mono<Map<String, Long>> countParsingJobsByStatus() {
        return groupCountQuery("""
                SELECT j.status AS k, COUNT(*) AS c
                FROM project_file_parsing_jobs j
                JOIN project_files f ON f.id = j.file_id
                JOIN projects p ON p.id = f.project_id
                JOIN users u ON u.id = p.user_id
                WHERE p.deleted_at IS NULL AND u.deleted_at IS NULL
                GROUP BY j.status
                """);
    }

    public Mono<Map<String, Long>> countEmbeddingJobsByStatus() {
        return groupCountQuery("""
                SELECT CASE WHEN j.status = 'FAILED' OR j.index_status = 'FAILED' THEN 'FAILED' ELSE j.status END AS k,
                       COUNT(*) AS c
                FROM project_file_embedding_jobs j
                JOIN project_files f ON f.id = j.file_id
                JOIN projects p ON p.id = f.project_id
                JOIN users u ON u.id = p.user_id
                WHERE p.deleted_at IS NULL AND u.deleted_at IS NULL
                GROUP BY 1
                """);
    }

    public Mono<Map<String, Long>> countEvaluationJobsByStatus() {
        return groupCountQuery("""
                SELECT CAST(j.status AS text) AS k, COUNT(*) AS c
                FROM evaluation_jobs j
                JOIN sessions s ON s.id = j.session_id
                JOIN projects p ON p.id = s.project_id
                JOIN users u ON u.id = p.user_id
                WHERE p.deleted_at IS NULL AND u.deleted_at IS NULL
                GROUP BY j.status
                """);
    }

    public Flux<AdminFailedJobItem> findRecentFailedJobs(int limit) {
        return databaseClient.sql("""
                SELECT job_type, job_id, project_id, project_title, error_code, occurred_at
                FROM (
                    SELECT 'PARSING' AS job_type, CAST(j.job_id AS text) AS job_id,
                           p.id AS project_id, p.title AS project_title,
                           COALESCE(j.error_code, 'FAILED') AS error_code, j.updated_at AS occurred_at
                    FROM project_file_parsing_jobs j
                    JOIN project_files f ON f.id = j.file_id
                    JOIN projects p ON p.id = f.project_id
                    JOIN users u ON u.id = p.user_id
                    WHERE j.status = 'FAILED' AND p.deleted_at IS NULL AND u.deleted_at IS NULL
                    UNION ALL
                    SELECT CASE WHEN j.index_status = 'FAILED' THEN 'EMBEDDING_INDEX' ELSE 'EMBEDDING' END AS job_type,
                           CAST(j.job_id AS text) AS job_id,
                           p.id AS project_id, p.title AS project_title,
                           COALESCE(j.error_code, j.index_error_code, 'FAILED') AS error_code,
                           COALESCE(j.indexed_at, p.updated_at) AS occurred_at
                    FROM project_file_embedding_jobs j
                    JOIN project_files f ON f.id = j.file_id
                    JOIN projects p ON p.id = f.project_id
                    JOIN users u ON u.id = p.user_id
                    WHERE (j.status = 'FAILED' OR j.index_status = 'FAILED')
                      AND p.deleted_at IS NULL AND u.deleted_at IS NULL
                    UNION ALL
                    SELECT 'EVALUATION' AS job_type, CAST(j.job_id AS text) AS job_id,
                           p.id AS project_id, p.title AS project_title,
                           COALESCE(j.error_code, 'FAILED') AS error_code, COALESCE(j.completed_at, j.created_at) AS occurred_at
                    FROM evaluation_jobs j
                    JOIN sessions s ON s.id = j.session_id
                    JOIN projects p ON p.id = s.project_id
                    JOIN users u ON u.id = p.user_id
                    WHERE j.status = 'FAILED' AND p.deleted_at IS NULL AND u.deleted_at IS NULL
                ) t
                ORDER BY occurred_at DESC NULLS LAST
                LIMIT :limit
                """)
                .bind("limit", limit)
                .map((row, meta) -> new AdminFailedJobItem(
                        row.get("job_type", String.class),
                        row.get("job_id", String.class),
                        String.valueOf(row.get("project_id", Long.class)),
                        row.get("project_title", String.class),
                        row.get("error_code", String.class),
                        row.get("occurred_at", OffsetDateTime.class)
                ))
                .all();
    }

    public Flux<AdminProjectItem> findAllProjects(int limit) {
        return databaseClient.sql("""
                SELECT p.id, p.title, CAST(p.status AS text) AS status,
                       u.name AS owner_name, u.email AS owner_email,
                       (SELECT COUNT(*) FROM project_files f WHERE f.project_id = p.id) AS file_count,
                       (SELECT COUNT(*) FROM sessions s WHERE s.project_id = p.id) AS session_count,
                       p.created_at, p.updated_at
                FROM projects p
                JOIN users u ON u.id = p.user_id
                WHERE p.deleted_at IS NULL AND u.deleted_at IS NULL
                ORDER BY p.updated_at DESC, p.id DESC
                LIMIT :limit
                """)
                .bind("limit", limit)
                .map((row, meta) -> new AdminProjectItem(
                        String.valueOf(row.get("id", Long.class)),
                        row.get("title", String.class),
                        row.get("status", String.class),
                        row.get("owner_name", String.class),
                        row.get("owner_email", String.class),
                        row.get("file_count", Long.class),
                        row.get("session_count", Long.class),
                        row.get("created_at", OffsetDateTime.class),
                        row.get("updated_at", OffsetDateTime.class)
                ))
                .all();
    }

    private Mono<Long> countQuery(String sql) {
        return databaseClient.sql(sql).mapValue(Long.class).one().defaultIfEmpty(0L);
    }

    private Mono<Map<String, Long>> groupCountQuery(String sql) {
        return databaseClient.sql(sql)
                .map((row, meta) -> Map.entry(row.get("k", String.class), row.get("c", Long.class)))
                .all()
                .collect(LinkedHashMap::new, (map, entry) -> map.put(entry.getKey(), entry.getValue()));
    }

    private AdminUserItem mapUser(Row row) {
        return new AdminUserItem(
                String.valueOf(row.get("id", Long.class)),
                row.get("email", String.class),
                row.get("name", String.class),
                UserRole.valueOf(row.get("role", String.class)),
                row.get("department", String.class),
                row.get("position", String.class),
                row.get("created_at", OffsetDateTime.class)
        );
    }
}
