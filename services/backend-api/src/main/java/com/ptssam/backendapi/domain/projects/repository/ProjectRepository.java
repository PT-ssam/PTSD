package com.ptssam.backendapi.domain.projects.repository;


import lombok.RequiredArgsConstructor;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.stereotype.Repository;
import reactor.core.publisher.Mono;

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
}
