package com.ptssam.backendapi.domain.personas;

import io.r2dbc.spi.Connection;
import io.r2dbc.spi.ConnectionFactory;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.core.io.ClassPathResource;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.TestPropertySource;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.List;
import java.util.UUID;

import static org.assertj.core.api.Assertions.assertThat;

@SpringBootTest
@ActiveProfiles({"local", "test"})
@TestPropertySource("classpath:application-test.properties")
@DisplayName("[DB] 최초 페르소나 공개 · V001 상태 보정")
class InitialPersonaReadyMigrationTest {
    private static final Duration TIMEOUT = Duration.ofSeconds(10);

    @Autowired ConnectionFactory connections;

    @Test
    @DisplayName("완료된 최초 구성만 보정하고 롤링 중 구 BE가 늦게 공개하는 구성도 READY로 전환한다")
    void repairsExistingAndLatePublications() throws Exception {
        String schema = "initial_persona_migration_" + UUID.randomUUID().toString().replace("-", "");
        Connection connection = Mono.from(connections.create()).block(TIMEOUT);
        try {
            Mono.from(connection.beginTransaction()).block(TIMEOUT);
            execute(connection, "CREATE SCHEMA " + schema);
            execute(connection, "SET LOCAL search_path TO " + schema);
            // 별도 스키마에서 V001 적용 전 구조와 데이터를 재현한다.
            execute(connection, new ClassPathResource("schema.sql").getContentAsString(StandardCharsets.UTF_8));
            execute(connection, """
                    INSERT INTO users(id,email,password,name,deleted_at) VALUES
                        (1,'active@example.invalid','unused','회원',NULL),
                        (2,'withdrawn@example.invalid','unused','탈퇴 회원',CURRENT_TIMESTAMP);

                    INSERT INTO projects(id,user_id,title,status,updated_at,deleted_at)
                    SELECT id, CASE WHEN id=5 THEN 2 ELSE 1 END, '프로젝트 ' || id,
                           CAST(CASE id WHEN 6 THEN 'READY' WHEN 7 THEN 'FAILED' ELSE 'PROCESSING' END AS project_status),
                           '2000-01-01T00:00:00Z',
                           CASE WHEN id IN (4,13) THEN '2001-01-01T00:00:00Z'::timestamptz END
                    FROM generate_series(1, 14) id;

                    INSERT INTO persona_sets(persona_set_id, project_id, revision_key)
                    SELECT id, id, CASE WHEN id=8 THEN decode(repeat('aa',32),'hex') ELSE NULL END
                    FROM generate_series(1, 14) id;

                    -- 9번은 타 프로젝트 구성, 10·11·12번은 아직 공개 전이다.
                    UPDATE projects SET initial_persona_set_id=CASE WHEN id=9 THEN 1 ELSE id END WHERE id<10 OR id IN (13,14);

                    INSERT INTO persona_generation_jobs(persona_set_id,status,completed_at,error_code)
                    SELECT id, CAST(CASE WHEN id IN (2,12,13) THEN 'PENDING' WHEN id=3 THEN 'FAILED' ELSE 'SUCCEEDED' END
                                    AS persona_generation_job_status),
                           CASE WHEN id NOT IN (2,12,13) THEN CURRENT_TIMESTAMP END,
                           CASE WHEN id=3 THEN 'MODEL_FAILURE' END
                    FROM generate_series(1, 14) id WHERE id<>10;

                    WITH members AS (
                        INSERT INTO personas(project_id,name,persona_position_id,persona_field_id,
                                             persona_gender_id,persona_affinity_id,prompt)
                        SELECT p.id, f.name, (SELECT min(persona_position_id) FROM persona_positions),
                               f.persona_field_id, (SELECT min(persona_gender_id) FROM persona_genders),
                               (SELECT min(persona_affinity_id) FROM persona_affinities), '위원 프롬프트'
                        FROM projects p CROSS JOIN persona_fields f WHERE f.required_for_initial
                        RETURNING project_id, persona_id
                    ), saved_questions AS (
                        INSERT INTO questions(persona_id,question_text)
                        SELECT persona_id, '기존 질문' FROM members WHERE project_id<>14
                    )
                    INSERT INTO persona_set_members(persona_set_id,persona_id,display_order)
                    SELECT project_id, persona_id, row_number() OVER (PARTITION BY project_id ORDER BY persona_id)-1
                    FROM members;
                    """);

            execute(connection, new ClassPathResource("db/migration/V001__repair_initial_persona_project_status.sql")
                    .getContentAsString(StandardCharsets.UTF_8));
            assertThat(projectStates(connection)).containsExactly(
                    "1:READY:true", "2:PROCESSING:false", "3:PROCESSING:false", "4:READY:true",
                    "5:PROCESSING:false", "6:READY:false", "7:FAILED:false", "8:PROCESSING:false",
                    "9:PROCESSING:false", "10:PROCESSING:false", "11:PROCESSING:false", "12:PROCESSING:false",
                    "13:PROCESSING:false", "14:PROCESSING:false");
            assertThat(readValues(connection, """
                    SELECT id || ':' || (deleted_at IS NOT DISTINCT FROM '2001-01-01T00:00:00Z'::timestamptz)
                    FROM projects WHERE id IN (4,13) ORDER BY id
                    """)).containsExactly("4:true", "13:true");

            // 복원 API처럼 삭제 시각만 비워도 이미 보정된 상태가 유지된다.
            assertThat(readValues(connection, """
                    UPDATE projects SET deleted_at=NULL WHERE id IN (4,13)
                    RETURNING id || ':' || status
                    """)).containsExactlyInAnyOrder("4:READY", "13:PROCESSING");

            // 구 BE처럼 상태는 건드리지 않고 최초 구성 ID만 저장한다.
            execute(connection, """
                    UPDATE projects SET initial_persona_set_id=id WHERE id IN (10,11,12);
                    """);
            assertThat(projectStates(connection)).endsWith(
                    "10:PROCESSING:false", "11:READY:true", "12:PROCESSING:false", "13:PROCESSING:false", "14:PROCESSING:false");
        } finally {
            try {
                Mono.from(connection.rollbackTransaction()).block(TIMEOUT);
            } finally {
                Mono.from(connection.close()).block(TIMEOUT);
            }
        }
    }

    private static List<String> projectStates(Connection connection) {
        return readValues(connection, """
                SELECT id || ':' || status || ':' || (updated_at <> '2000-01-01T00:00:00Z')
                FROM projects ORDER BY id
                """);
    }

    private static List<String> readValues(Connection connection, String sql) {
        return Flux.from(connection.createStatement(sql).execute())
                .concatMap(result -> result.map((row, metadata) -> row.get(0, String.class)))
                .collectList().block(TIMEOUT);
    }

    private static void execute(Connection connection, String sql) {
        Flux.from(connection.createStatement(sql).execute()).concatMap(result -> result.getRowsUpdated())
                .then().block(TIMEOUT);
    }
}
