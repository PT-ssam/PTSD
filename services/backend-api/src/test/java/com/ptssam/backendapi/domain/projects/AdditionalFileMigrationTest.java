package com.ptssam.backendapi.domain.projects;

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
import java.util.UUID;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

@SpringBootTest
@ActiveProfiles({"local", "test"})
@TestPropertySource("classpath:application-test.properties")
@DisplayName("[DB] 추가자료 · 기존 데이터 마이그레이션")
class AdditionalFileMigrationTest {
    private static final Duration TIMEOUT = Duration.ofSeconds(10);
    @Autowired ConnectionFactory connections;

    @Test
    @DisplayName("013 적용 → 기존 ID·S3 키 보존, 추가자료 복수 허용, 제안서 단일 유지")
    void migratesCompletedFilesWithoutChangingKeys() throws Exception {
        inLegacySchema(connection -> {
            execute(connection, "INSERT INTO projects VALUES (1, 'READY')");
            execute(connection, "INSERT INTO project_files VALUES (1, 1, 'PRESENTATION', 'projects/1/PRESENTATION/old.pdf')");
            execute(connection, migration());
            assertThat(text(connection, "SELECT id || ':' || file_type::text || ':' || storage_key FROM project_files WHERE id=1"))
                    .isEqualTo("1:ADDITIONAL:projects/1/PRESENTATION/old.pdf");
            execute(connection, "INSERT INTO project_files VALUES (2, 1, 'ADDITIONAL', 'new.pdf'), (3, 1, 'PROPOSAL', 'proposal.pdf')");
            assertThatThrownBy(() -> execute(connection,
                    "INSERT INTO project_files VALUES (4, 1, 'PROPOSAL', 'another.pdf')"))
                    .isInstanceOf(io.r2dbc.spi.R2dbcDataIntegrityViolationException.class);
            assertThat(text(connection, "SELECT count(*)::text FROM project_files WHERE file_type='ADDITIONAL'"))
                    .isEqualTo("2");
        });
    }

    @Test
    @DisplayName("옛 발표자료 업로드 진행 중 → 013 거절, 롤백 후 원래 타입 유지")
    void rejectsMigrationOfUnfinishedLegacyUpload() throws Exception {
        inLegacySchema(connection -> {
            execute(connection, "INSERT INTO projects VALUES (1, 'UPLOADING')");
            execute(connection, "INSERT INTO project_files VALUES (1, 1, 'PRESENTATION', 'old.pdf')");
            assertThatThrownBy(() -> execute(connection, migration()))
                    .hasMessageContaining("013");
            execute(connection, "ROLLBACK");
            assertThat(text(connection, "SELECT file_type::text FROM project_files WHERE id=1"))
                    .isEqualTo("PRESENTATION");
        });
    }

    // 실제 PostgreSQL의 별도 스키마에서만 이전 구조를 재현한다.
    private void inLegacySchema(Scenario scenario) throws Exception {
        String schema = "additional_migration_" + UUID.randomUUID().toString().replace("-", "");
        Connection connection = Mono.from(connections.create()).block(TIMEOUT);
        try {
            execute(connection, "CREATE SCHEMA " + schema);
            execute(connection, "SET search_path TO " + schema);
            execute(connection, "CREATE TYPE project_file_type AS ENUM ('RFP','PROPOSAL','EXPECTED_QA','PRESENTATION')");
            execute(connection, "CREATE TABLE projects (id BIGINT PRIMARY KEY, status TEXT NOT NULL)");
            execute(connection, "CREATE TABLE project_files (id BIGINT PRIMARY KEY, project_id BIGINT, file_type project_file_type, storage_key TEXT UNIQUE)");
            execute(connection, "CREATE UNIQUE INDEX project_files_single_type_uq ON project_files(project_id,file_type) WHERE file_type <> 'RFP'");
            scenario.run(connection);
        } finally {
            try {
                execute(connection, "ROLLBACK");
                execute(connection, "RESET search_path");
                execute(connection, "DROP SCHEMA IF EXISTS " + schema + " CASCADE");
            } finally {
                Mono.from(connection.close()).block(TIMEOUT);
            }
        }
    }

    private static String migration() throws Exception {
        try (var input = new ClassPathResource("fixtures/legacy-db/013-allow-multiple-additional-files.sql").getInputStream()) {
            return new String(input.readAllBytes(), StandardCharsets.UTF_8);
        }
    }

    private static void execute(Connection connection, String sql) {
        Flux.from(connection.createStatement(sql).execute()).concatMap(result -> result.getRowsUpdated())
                .then().block(TIMEOUT);
    }

    private static String text(Connection connection, String sql) {
        return Flux.from(connection.createStatement(sql).execute())
                .concatMap(result -> result.map((row, metadata) -> row.get(0, String.class)))
                .single().block(TIMEOUT);
    }

    @FunctionalInterface
    private interface Scenario { void run(Connection connection) throws Exception; }
}
