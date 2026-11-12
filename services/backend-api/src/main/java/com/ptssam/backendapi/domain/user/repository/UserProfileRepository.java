package com.ptssam.backendapi.domain.user.repository;

import com.ptssam.backendapi.domain.user.dto.UserProfileResponse;
import com.ptssam.backendapi.domain.user.entity.UserRole;
import io.r2dbc.spi.Row;
import lombok.RequiredArgsConstructor;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.stereotype.Repository;
import reactor.core.publisher.Mono;

@Repository
@RequiredArgsConstructor
public class UserProfileRepository {

    private static final String PROFILE_QUERY = """
            SELECT u.id, u.email, u.name, CAST(u.role AS text) AS role,
                   c.name AS company, d.name AS department, p.name AS position
            FROM profile u
            LEFT JOIN job_positions p ON p.id = u.job_position_id
            LEFT JOIN departments d ON d.id = p.department_id
            LEFT JOIN companies c ON c.id = d.company_id
            """;

    private final DatabaseClient databaseClient;

    public Mono<UserProfileResponse> findActiveProfileById(long userId) {
        return databaseClient.sql("""
                WITH profile AS (
                    SELECT id, email, name, role, job_position_id
                    FROM users WHERE id = :id AND deleted_at IS NULL
                )
                """ + PROFILE_QUERY)
                .bind("id", userId)
                .map((row, metadata) -> mapProfile(row))
                .one();
    }

    public Mono<UserProfileResponse> updateActiveName(long userId, String name) {
        return databaseClient.sql("""
                WITH profile AS (
                    UPDATE users SET name = :name, updated_at = CURRENT_TIMESTAMP
                    WHERE id = :id AND deleted_at IS NULL
                    RETURNING id, email, name, role, job_position_id
                )
                """ + PROFILE_QUERY)
                .bind("id", userId)
                .bind("name", name)
                .map((row, metadata) -> mapProfile(row))
                .one();
    }

    public Mono<Long> findCompanyOnlyPositionId(long companyId) {
        return databaseClient.sql("""
                SELECT p.id FROM job_positions p
                JOIN departments d ON d.id = p.department_id
                WHERE d.company_id = :id AND d.name IS NULL AND p.name IS NULL
                """)
                .bind("id", companyId)
                .mapValue(Long.class)
                .one();
    }

    public Mono<Long> findSelectablePositionId(long jobPositionId) {
        return databaseClient.sql("""
                SELECT p.id FROM job_positions p
                JOIN departments d ON d.id = p.department_id
                WHERE p.id = :id AND d.name IS NOT NULL AND p.name IS NOT NULL
                """)
                .bind("id", jobPositionId)
                .mapValue(Long.class)
                .one();
    }

    private static UserProfileResponse mapProfile(Row row) {
        return new UserProfileResponse(
                row.get("id", Long.class),
                row.get("email", String.class),
                row.get("name", String.class),
                UserRole.valueOf(row.get("role", String.class)),
                row.get("company", String.class),
                row.get("department", String.class),
                row.get("position", String.class));
    }
}
