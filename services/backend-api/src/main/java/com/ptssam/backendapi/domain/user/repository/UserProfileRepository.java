package com.ptssam.backendapi.domain.user.repository;

import lombok.RequiredArgsConstructor;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.stereotype.Repository;
import reactor.core.publisher.Mono;

@Repository
@RequiredArgsConstructor
public class UserProfileRepository {

    private final DatabaseClient databaseClient;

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

}
