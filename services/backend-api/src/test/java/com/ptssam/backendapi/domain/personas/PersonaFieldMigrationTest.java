package com.ptssam.backendapi.domain.personas;

import io.r2dbc.spi.Connection;
import io.r2dbc.spi.ConnectionFactory;
import io.r2dbc.spi.Result;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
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
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

@SpringBootTest
@ActiveProfiles({"local", "test"})
@TestPropertySource("classpath:application-test.properties")
@DisplayName("[DB] 최초 페르소나 필수 분야 · 023 마이그레이션")
class PersonaFieldMigrationTest {
    private static final Duration TIMEOUT = Duration.ofSeconds(10);
    @Autowired ConnectionFactory connections;
    private Connection connection;

    @BeforeEach
    void prepareLegacyFields() {
        connection = Mono.from(connections.create()).block(TIMEOUT);
        // 이 연결에서는 023이 같은 이름의 임시 테이블에 적용된다.
        execute("CREATE TEMP TABLE persona_fields (code VARCHAR(100) NOT NULL UNIQUE)");
        execute("""
                INSERT INTO pg_temp.persona_fields (code)
                VALUES ('FINANCE'), ('TECHNOLOGY'), ('SECURITY'), ('DOMAIN'), ('OPERATIONS'), ('CUSTOM')
                """);
    }

    @AfterEach
    void releaseConnection() {
        try {
            execute("ROLLBACK");
            execute("DROP TABLE IF EXISTS pg_temp.persona_fields");
        } finally {
            Mono.from(connection.close()).block(TIMEOUT);
        }
    }

    @Test
    @DisplayName("기존 기본 분야 다섯 개만 필수로 지정하고 기존·신규 커스텀 분야는 선택으로 둔다")
    void backfillsOnlyDefaultFields() throws IOException {
        execute(migration());
        // 023 끝의 COMMIT이 빠졌다면 여기서 컬럼과 필수 지정이 함께 사라진다.
        execute("ROLLBACK");
        execute("INSERT INTO pg_temp.persona_fields (code) VALUES ('NEW_CUSTOM')");
        assertThat(strings("SELECT code FROM pg_temp.persona_fields WHERE required_for_initial"))
                .containsExactlyInAnyOrder("FINANCE", "TECHNOLOGY", "SECURITY", "DOMAIN", "OPERATIONS");
        assertThat(strings("SELECT code FROM pg_temp.persona_fields WHERE NOT required_for_initial"))
                .containsExactlyInAnyOrder("CUSTOM", "NEW_CUSTOM");
    }

    @Test
    @DisplayName("기본 코드 하나가 바뀌면 023을 거절하고 롤백 후 기존 컬럼과 데이터를 보존한다")
    void rejectsIncompleteBackfill() throws IOException {
        execute("UPDATE pg_temp.persona_fields SET code='RENAMED' WHERE code='FINANCE'");
        String script = migration();
        assertThatThrownBy(() -> execute(script)).hasMessageContaining("023:").hasMessageContaining("4개");
        execute("ROLLBACK");
        assertThat(strings("""
                SELECT attname::text FROM pg_attribute
                WHERE attrelid='pg_temp.persona_fields'::regclass AND attnum > 0 AND NOT attisdropped
                """)).containsExactly("code");
        assertThat(strings("SELECT code FROM pg_temp.persona_fields"))
                .containsExactlyInAnyOrder("RENAMED", "TECHNOLOGY", "SECURITY", "DOMAIN", "OPERATIONS", "CUSTOM");
    }

    private String migration() throws IOException {
        return new ClassPathResource("fixtures/legacy-db/023-mark-initial-persona-fields.sql")
                .getContentAsString(StandardCharsets.UTF_8);
    }

    private void execute(String sql) {
        Flux.from(connection.createStatement(sql).execute()).concatMap(Result::getRowsUpdated).then().block(TIMEOUT);
    }

    private List<String> strings(String sql) {
        return Flux.from(connection.createStatement(sql).execute())
                .concatMap(result -> result.map((row, metadata) -> row.get(0, String.class)))
                .collectList().block(TIMEOUT);
    }
}
