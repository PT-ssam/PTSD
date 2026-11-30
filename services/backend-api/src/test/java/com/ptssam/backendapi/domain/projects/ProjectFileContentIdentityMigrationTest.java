package com.ptssam.backendapi.domain.projects;

import io.r2dbc.spi.Connection;
import io.r2dbc.spi.ConnectionFactory;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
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
@DisplayName("[DB] 파일 내용 식별자 · 014 마이그레이션")
class ProjectFileContentIdentityMigrationTest {
    private static final Duration TIMEOUT = Duration.ofSeconds(10);
    private static final String HASH = "a".repeat(64);
    private static final String OTHER_HASH = "b".repeat(64);
    private static final String LEGACY_UUID = "12345678-1234-4321-8123-123456789abc";
    @Autowired ConnectionFactory connections;

    @Test
    @DisplayName("현재 9형식·옛 발표자료 직접/UUID 키 → 해시 복원·행과 스냅샷 보존")
    void backfillsVerifiedLayoutsWithoutChangingKeysOrSnapshots() throws Exception {
        inLegacySchema(connection -> {
            int id = 1;
            for (String extension : new String[]{"pdf", "hwp", "hwpx", "doc", "docx", "ppt", "pptx", "md", "txt"}) {
                insertLegacy(connection, id++, 1, "RFP", "projects/1/RFP/" + HASH + "." + extension);
            }
            insertLegacy(connection, id++, 1, "ADDITIONAL", "projects/1/ADDITIONAL/" + HASH + ".txt");
            insertLegacy(connection, id++, 1, "ADDITIONAL", "projects/1/PRESENTATION/" + HASH + ".pdf");
            insertLegacy(connection, id++, 1, "ADDITIONAL", "projects/1/PRESENTATION/" + LEGACY_UUID + "/" + OTHER_HASH + ".pptx");
            insertLegacy(connection, id++, 1, "PROPOSAL", "projects/1/PROPOSAL/" + HASH + ".pdf");
            insertLegacy(connection, id, 1, "EXPECTED_QA", "projects/1/EXPECTED_QA/" + HASH + ".pdf");
            saveSnapshot(connection);
            String before = legacyRows(connection);
            String snapshot = text(connection, "SELECT files::text FROM project_document_jobs");
            execute(connection, migration());
            assertThat(legacyRows(connection)).isEqualTo(before);
            assertThat(text(connection, "SELECT files::text FROM project_document_jobs")).isEqualTo(snapshot);
            assertThat(text(connection, "SELECT count(*)::text FROM project_files WHERE content_sha256 = '" + HASH + "'"))
                    .isEqualTo("13");
            assertThat(text(connection, "SELECT content_sha256 || ':' || file_extension FROM project_files WHERE id=12"))
                    .isEqualTo(OTHER_HASH + ":pptx");
            assertThat(text(connection, "SELECT count(DISTINCT file_extension)::text FROM project_files WHERE file_type='RFP'"))
                    .isEqualTo("9");
        });
    }

    @ParameterizedTest(name = "{index}. {0} 파일 중복 등록 검증")
    @ValueSource(strings = {"RFP", "ADDITIONAL"})
    @DisplayName("동일 프로젝트·종류·내용·형식 중복 거부, 키가 달라도 기존 행 재사용")
    void enforcesIdentityOnlyForMultipleFileTypes(String type) throws Exception {
        inLegacySchema(connection -> {
            execute(connection, migration());
            insertNew(connection, 1, 1, type, "original-key", HASH, "pdf");
            assertThatThrownBy(() -> insertNew(connection, 2, 1, type, "different-key", HASH, "pdf"))
                    .isInstanceOf(io.r2dbc.spi.R2dbcDataIntegrityViolationException.class);
            execute(connection, "INSERT INTO project_files VALUES (2,1,'" + type + "','retry-key','" + HASH + "','pdf') "
                    + "ON CONFLICT (project_id,file_type,content_sha256,file_extension) "
                    + "WHERE file_type IN ('RFP','ADDITIONAL') DO UPDATE SET storage_key=project_files.storage_key");
            assertThat(text(connection, "SELECT storage_key FROM project_files WHERE id=1")).isEqualTo("original-key");
            insertNew(connection, 3, 1, type, "other-format", HASH, "txt");
            insertNew(connection, 4, 1, type, "other-content", OTHER_HASH, "pdf");
            insertNew(connection, 5, 2, type, "other-project", HASH, "pdf");
            insertNew(connection, 6, 1, type.equals("RFP") ? "ADDITIONAL" : "RFP", "other-type", HASH, "pdf");
            assertThat(text(connection, "SELECT count(*)::text FROM project_files")).isEqualTo("5");
        });
    }

    @ParameterizedTest(name = "{index}. {0} 파일 중복 등록 검증")
    @ValueSource(strings = {"PROPOSAL", "EXPECTED_QA"})
    @DisplayName("제안서·예상 질의응답은 내용이 달라도 종류별로 한 개만 등록된다")
    void preservesSingleTypeArbiter(String type) throws Exception {
        inLegacySchema(connection -> {
            execute(connection, migration());
            insertNew(connection, 1, 1, type, "original", HASH, "pdf");
            execute(connection, "INSERT INTO project_files VALUES (2,1,'" + type + "','retry','" + HASH + "','pdf') "
                    + "ON CONFLICT (project_id,file_type) WHERE file_type IN ('PROPOSAL','EXPECTED_QA') "
                    + "DO UPDATE SET storage_key=project_files.storage_key");
            assertThat(text(connection, "SELECT count(*)::text FROM project_files")).isEqualTo("1");
            assertThat(text(connection, "SELECT storage_key FROM project_files")).isEqualTo("original");
            assertThatThrownBy(() -> insertNew(connection, 3, 1, type, "different", OTHER_HASH, "txt"))
                    .isInstanceOf(io.r2dbc.spi.R2dbcDataIntegrityViolationException.class);
            String predicate = text(connection, "SELECT pg_get_expr(i.indpred,i.indrelid) FROM pg_index i "
                    + "JOIN pg_class c ON c.oid=i.indexrelid JOIN pg_namespace n ON n.oid=c.relnamespace "
                    + "WHERE c.relname='project_files_content_identity_uq' AND n.nspname=current_schema()");
            assertThat(predicate).contains("RFP", "ADDITIONAL").doesNotContain("PROPOSAL", "EXPECTED_QA");
        });
    }

    @Test
    @DisplayName("필수 소문자 해시·9형식 확장자 및 기존 storage_key 유니크 제약 유지")
    void validatesMandatoryMetadataAndStorageKeyUniqueness() throws Exception {
        inLegacySchema(connection -> {
            execute(connection, migration());
            insertNew(connection, 1, 1, "RFP", "key", HASH, "pdf");
            for (String hash : new String[]{"A".repeat(64), "g".repeat(64), "a".repeat(63)}) {
                assertThatThrownBy(() -> insertNew(connection, 2, 1, "RFP", "bad", hash, "pdf"))
                        .isInstanceOf(io.r2dbc.spi.R2dbcDataIntegrityViolationException.class);
            }
            for (String extension : new String[]{"PDF", "exe", ""}) {
                assertThatThrownBy(() -> insertNew(connection, 2, 1, "RFP", "bad", HASH, extension))
                        .isInstanceOf(io.r2dbc.spi.R2dbcDataIntegrityViolationException.class);
            }
            assertThatThrownBy(() -> execute(connection, "INSERT INTO project_files VALUES (2,1,'RFP','bad',NULL,'pdf')"))
                    .isInstanceOf(io.r2dbc.spi.R2dbcDataIntegrityViolationException.class);
            assertThatThrownBy(() -> execute(connection, "INSERT INTO project_files VALUES (2,1,'RFP','bad','" + HASH + "',NULL)"))
                    .isInstanceOf(io.r2dbc.spi.R2dbcDataIntegrityViolationException.class);
            assertThatThrownBy(() -> insertNew(connection, 2, 2, "RFP", "key", OTHER_HASH, "txt"))
                    .isInstanceOf(io.r2dbc.spi.R2dbcDataIntegrityViolationException.class);
        });
    }

    @ParameterizedTest(name = "{index}. 지원 불가 키 {0}")
    @ValueSource(strings = {
            "projects/1/ADDITIONAL/old.pdf", "projects/1/ADDITIONAL/{hash}.PDF",
            "projects/2/ADDITIONAL/{hash}.pdf", "projects/1/RFP/{hash}.pdf",
            "projects/1/ADDITIONAL/{hash}.exe", "projects/1/ADDITIONAL/{hash}.pdf/extra",
            "projects/1/ADDITIONAL/12345678-1234-4321-8123-123456789abc/{hash}.pdf"
    })
    @DisplayName("복원 불가·불일치 키 → 014 중단·원래 행/스냅샷/스키마 유지")
    void abortsUnknownLayoutsWithoutGuessing(String key) throws Exception {
        inLegacySchema(connection -> {
            insertLegacy(connection, 1, 1, "ADDITIONAL", key.replace("{hash}", HASH));
            saveSnapshot(connection);
            assertRollbackPreservesData(connection);
        });
    }

    @Test
    @DisplayName("서로 다른 옛 발표자료 키가 같은 내용 식별자 → 자동 병합 없이 전체 롤백")
    void abortsDuplicateBackfillWithoutDroppingFiles() throws Exception {
        inLegacySchema(connection -> {
            insertLegacy(connection, 1, 1, "ADDITIONAL", "projects/1/PRESENTATION/" + HASH + ".pdf");
            insertLegacy(connection, 2, 1, "ADDITIONAL", "projects/1/PRESENTATION/" + LEGACY_UUID + "/" + HASH + ".pdf");
            saveSnapshot(connection);
            assertRollbackPreservesData(connection);
        });
    }

    // 변환에 실패하면 기존 파일·분석 목록과 테이블 구조까지 원래 상태인지 확인한다.
    private static void assertRollbackPreservesData(Connection connection) throws Exception {
        String rows = legacyRows(connection);
        String snapshot = text(connection, "SELECT files::text FROM project_document_jobs");
        assertThatThrownBy(() -> execute(connection, migration())).hasMessageContaining("014");
        execute(connection, "ROLLBACK");
        assertThat(legacyRows(connection)).isEqualTo(rows);
        assertThat(text(connection, "SELECT files::text FROM project_document_jobs")).isEqualTo(snapshot);
        assertThat(text(connection, "SELECT count(*)::text FROM information_schema.columns WHERE table_schema=current_schema() "
                + "AND table_name='project_files' AND column_name IN ('content_sha256','file_extension')")).isEqualTo("0");
    }

    private static void saveSnapshot(Connection connection) {
        execute(connection, "INSERT INTO project_document_jobs SELECT 1, jsonb_agg(jsonb_build_object('fileType',file_type,'storageKey',storage_key) ORDER BY id) FROM project_files");
    }

    private static String legacyRows(Connection connection) {
        return text(connection, "SELECT jsonb_agg(jsonb_build_array(id,project_id,file_type,storage_key) ORDER BY id)::text FROM project_files");
    }

    private static void insertLegacy(Connection connection, int id, int project, String type, String key) {
        execute(connection, "INSERT INTO project_files VALUES (" + id + "," + project + ",'" + type + "','" + key + "')");
    }

    private static void insertNew(Connection connection, int id, int project, String type, String key, String hash, String extension) {
        execute(connection, "INSERT INTO project_files VALUES (" + id + "," + project + ",'" + type + "','" + key + "','" + hash + "','" + extension + "')");
    }

    // 사례마다 별도 스키마에 013 적용 상태를 만들고 실제 014 SQL을 실행한다.
    private void inLegacySchema(Scenario scenario) throws Exception {
        String schema = "content_identity_migration_" + UUID.randomUUID().toString().replace("-", "");
        Connection connection = Mono.from(connections.create()).block(TIMEOUT);
        try {
            execute(connection, "CREATE SCHEMA " + schema);
            execute(connection, "SET search_path TO " + schema);
            execute(connection, "CREATE TYPE project_file_type AS ENUM ('RFP','PROPOSAL','EXPECTED_QA','ADDITIONAL')");
            execute(connection, "CREATE TABLE project_files (id BIGINT PRIMARY KEY, project_id BIGINT NOT NULL, file_type project_file_type NOT NULL, storage_key TEXT NOT NULL UNIQUE)");
            execute(connection, "CREATE UNIQUE INDEX project_files_single_type_uq ON project_files(project_id,file_type) WHERE file_type IN ('PROPOSAL','EXPECTED_QA')");
            execute(connection, "CREATE TABLE project_document_jobs (project_id BIGINT PRIMARY KEY, files JSONB NOT NULL)");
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
        try (var input = new ClassPathResource("fixtures/legacy-db/014-add-project-file-content-identity.sql").getInputStream()) {
            return new String(input.readAllBytes(), StandardCharsets.UTF_8);
        }
    }

    private static void execute(Connection connection, String sql) {
        Flux.from(connection.createStatement(sql).execute()).concatMap(result -> result.getRowsUpdated()).then().block(TIMEOUT);
    }

    private static String text(Connection connection, String sql) {
        return Flux.from(connection.createStatement(sql).execute())
                .concatMap(result -> result.map((row, metadata) -> row.get(0, String.class))).single().block(TIMEOUT);
    }

    @FunctionalInterface
    private interface Scenario { void run(Connection connection) throws Exception; }
}
