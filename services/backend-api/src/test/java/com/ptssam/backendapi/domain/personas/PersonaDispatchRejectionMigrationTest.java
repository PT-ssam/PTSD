package com.ptssam.backendapi.domain.personas;

import io.r2dbc.spi.Connection;
import io.r2dbc.spi.ConnectionFactory;
import io.r2dbc.spi.Result;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.core.io.ClassPathResource;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.TestPropertySource;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

import java.io.IOException;
import java.time.Duration;
import java.util.List;

import static java.nio.charset.StandardCharsets.UTF_8;
import static org.assertj.core.api.Assertions.assertThat;

@SpringBootTest
@ActiveProfiles({"local", "test"})
@TestPropertySource("classpath:application-test.properties")
@DisplayName("[DB] 최초 페르소나 작업 · V002 마이그레이션")
class PersonaDispatchRejectionMigrationTest {
    private static final Duration TIMEOUT = Duration.ofSeconds(10);
    private static final ClassPathResource MIGRATION =
            new ClassPathResource("db/migration/V002__recover_persona_dispatch_rejection.sql");
    private static final ClassPathResource RECONCILIATION =
            new ClassPathResource("db/maintenance/reconcile-initial-persona-project-status.sql");
    @Autowired ConnectionFactory connections;

    @Test
    @DisplayName("종료된 최초 구성으로 프로젝트를 복구하고 불완전·진행 중·커스텀 구성은 유지한다")
    void repairsOnlyVerifiedInitialResults() throws IOException {
        var connection = Mono.from(connections.create()).block(TIMEOUT);
        try {
            // 배포 DB의 기존 상태를 임시 테이블에 재현해 통합 테스트 데이터와 분리한다.
            execute(connection, """
                    CREATE TEMP TABLE projects (
                        id BIGINT PRIMARY KEY, status project_status, initial_persona_set_id BIGINT,
                        deleted_at TIMESTAMPTZ, updated_at TIMESTAMPTZ DEFAULT 'epoch'
                    );
                    CREATE TEMP TABLE persona_sets (persona_set_id BIGINT, project_id BIGINT, revision_key BYTEA);
                    CREATE TEMP TABLE persona_generation_jobs (
                        persona_generation_job_id UUID DEFAULT gen_random_uuid(),
                        persona_set_id BIGINT, status persona_generation_job_status, dispatch_attempts INTEGER DEFAULT 1
                    );
                    CREATE TEMP TABLE persona_set_members (persona_set_id BIGINT, persona_id BIGINT);
                    CREATE TEMP TABLE personas (persona_id BIGINT, project_id BIGINT, prompt TEXT);
                    CREATE TEMP TABLE questions (persona_id BIGINT);

                    INSERT INTO projects (id, status, initial_persona_set_id, deleted_at) VALUES
                        (1, 'PROCESSING', 1, NULL), (2, 'PROCESSING', NULL, NULL), (3, 'PROCESSING', NULL, NULL),
                        (4, 'PROCESSING', 4, NULL), (5, 'READY', NULL, NULL), (6, 'PROCESSING', NULL, NULL),
                        (7, 'PROCESSING', NULL, NULL), (8, 'PROCESSING', 8, 'epoch'),
                        (9, 'PROCESSING', 1, NULL), (10, 'PROCESSING', NULL, NULL),
                        (11, 'PROCESSING', NULL, NULL);
                    INSERT INTO persona_sets VALUES
                        (1, 1, NULL), (2, 2, NULL), (3, 3, NULL), (4, 4, NULL), (5, 5, NULL),
                        (7, 7, decode(repeat('0a', 32), 'hex')), (8, 8, NULL), (10, 10, NULL),
                        (11, 10, NULL), (12, 11, NULL);
                    INSERT INTO persona_generation_jobs (persona_set_id, status) VALUES
                        (1, 'SUCCEEDED'), (2, 'FAILED'), (3, 'PENDING'), (4, 'SUCCEEDED'),
                        (5, 'FAILED'), (7, 'FAILED'), (8, 'SUCCEEDED'), (10, 'FAILED'), (11, 'DISPATCHED'),
                        (12, 'PENDING');
                    INSERT INTO personas
                        SELECT project_id * 10 + n, project_id, '위원 프롬프트'
                        FROM (VALUES (1), (4), (8), (11)) AS verified(project_id) CROSS JOIN generate_series(1, 5) AS n;
                    INSERT INTO persona_set_members
                        SELECT CASE WHEN project_id = 11 THEN 12 ELSE project_id END, persona_id FROM personas;
                    INSERT INTO questions SELECT persona_id FROM personas WHERE persona_id <> 45;
                    """);
            execute(connection, MIGRATION.getContentAsString(UTF_8));
            var beforeRepair = Flux.from(connection.createStatement("""
                    SELECT id || ':' || status::text FROM pg_temp.projects WHERE id IN (1, 2) ORDER BY id
                    """).execute()).concatMap(result -> result.map((row, metadata) -> row.get(0, String.class)))
                    .collectList().block(TIMEOUT);
            assertThat(beforeRepair).containsExactly("1:PROCESSING", "2:PROCESSING");

            String repair = RECONCILIATION.getContentAsString(UTF_8);
            execute(connection, repair);

            var states = Flux.from(connection.createStatement("""
                    SELECT id || ':' || status::text || ':' || (updated_at <> 'epoch')::text
                    FROM pg_temp.projects ORDER BY id
                    """).execute()).concatMap(result -> result.map((row, metadata) -> row.get(0, String.class)))
                    .collectList().block(TIMEOUT);
            assertThat(states).containsExactly("1:READY:true", "2:FAILED:true", "3:PROCESSING:false",
                    "4:PROCESSING:false", "5:READY:false", "6:PROCESSING:false", "7:PROCESSING:false",
                    "8:READY:true", "9:PROCESSING:false", "10:PROCESSING:false", "11:PROCESSING:false");
            var preserved = Flux.from(connection.createStatement("""
                    SELECT (SELECT deleted_at = 'epoch' FROM pg_temp.projects WHERE id=8)
                       AND NOT EXISTS (SELECT 1 FROM pg_temp.persona_generation_jobs
                                       WHERE dispatch_rejection_retry_at IS NOT NULL)
                    """).execute()).concatMap(result -> result.map((row, metadata) -> row.get(0, Boolean.class)))
                    .single().block(TIMEOUT);
            assertThat(preserved).isTrue();
            // 첫 적용 뒤 구버전이 종료 결과를 저장할 수 있다. 구버전 UPDATE는 새 컬럼을 건드리지 않는다.
            execute(connection, """
                    UPDATE persona_generation_jobs SET dispatch_rejection_retry_at=now() WHERE persona_set_id=12;
                    UPDATE persona_generation_jobs SET status='SUCCEEDED' WHERE persona_set_id=12;
                    UPDATE projects SET initial_persona_set_id=12 WHERE id=11;
                    UPDATE persona_generation_jobs SET status='FAILED' WHERE persona_set_id=3;
                    """);
            execute(connection, repair);
            var late = repairedStates(connection);
            assertThat(late).containsExactly("FAILED", "READY");
            execute(connection, repair);
            assertThat(repairedStates(connection)).isEqualTo(late);
        } finally {
            try {
                execute(connection, "ROLLBACK");
                execute(connection, """
                        DROP TABLE IF EXISTS pg_temp.projects, pg_temp.persona_sets, pg_temp.persona_generation_jobs,
                            pg_temp.persona_set_members, pg_temp.personas, pg_temp.questions
                        """);
            } finally {
                Mono.from(connection.close()).block(TIMEOUT);
            }
        }
    }

    @Test
    @DisplayName("작업 조회가 테이블 잠금을 잡고 있어도 프로젝트 상태 보정이 끝난다")
    void repairsWhileAnotherConnectionReadsJobs() throws IOException {
        var reader = Mono.from(connections.create()).block(TIMEOUT);
        try {
            execute(reader, "BEGIN; LOCK TABLE persona_generation_jobs IN ACCESS SHARE MODE");
            var repair = Mono.from(connections.create()).block(TIMEOUT);
            try {
                execute(repair, "SET lock_timeout='1s'");
                execute(repair, RECONCILIATION.getContentAsString(UTF_8));
            } finally {
                try {
                    execute(repair, "ROLLBACK; RESET lock_timeout");
                } finally {
                    Mono.from(repair.close()).block(TIMEOUT);
                }
            }
        } finally {
            try {
                execute(reader, "ROLLBACK");
            } finally {
                Mono.from(reader.close()).block(TIMEOUT);
            }
        }
    }

    private List<String> repairedStates(Connection connection) {
        return Flux.from(connection.createStatement("""
                SELECT status::text FROM pg_temp.projects WHERE id IN (3, 11) ORDER BY id
                """).execute()).concatMap(result -> result.map((row, metadata) -> row.get(0, String.class)))
                .collectList().block(TIMEOUT);
    }

    private void execute(Connection connection, String sql) {
        Flux.from(connection.createStatement(sql).execute()).concatMap(Result::getRowsUpdated).then().block(TIMEOUT);
    }
}
