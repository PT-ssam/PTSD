package com.ptssam.backendapi.domain.notifications;

import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.ResultSet;
import java.sql.Statement;
import java.util.UUID;
import org.flywaydb.core.Flyway;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.junit.jupiter.api.DisplayName;

import static org.assertj.core.api.Assertions.assertThat;

@DisplayName("[DB] V005 알림 이력 마이그레이션")
class NotificationMigrationTest {
    @ParameterizedTest(name = "V004 고아 알림 존재 여부 = {0}")
    @ValueSource(booleans = {false, true})
    @DisplayName("V003에서 연속 적용하거나 V004에서 재개해도 알림 이력을 보존한다")
    void preservesHistory(boolean hasOrphan) throws Exception {
        String url = "jdbc:postgresql://localhost:" + System.getenv().getOrDefault("PTSSAM_TEST_DB_PORT", "5432")
                + "/ptssam_test";
        var env = System.getenv();
        String user = env.getOrDefault("SPRING_R2DBC_USERNAME", env.get("DB_USERNAME"));
        String password = env.getOrDefault("SPRING_R2DBC_PASSWORD", env.get("DB_PASSWORD"));
        String schema = "notification_migration_" + UUID.randomUUID().toString().replace("-", "");
        try (Connection connection = DriverManager.getConnection(url, user, password);
             Statement sql = connection.createStatement()) {
            sql.execute("CREATE SCHEMA " + schema);
            try {
                sql.execute("SET search_path TO " + schema);
                sql.execute("CREATE TABLE users (id bigint PRIMARY KEY)");
                sql.execute("CREATE TABLE projects (id bigint PRIMARY KEY)");
                sql.execute("CREATE TABLE evaluation_jobs (job_id uuid PRIMARY KEY)");
                Flyway flyway = Flyway.configure().dataSource(url, user, password)
                        .schemas(schema).baselineVersion("3").target("5").load();
                flyway.baseline();
                String orphan = null;
                if (hasOrphan) {
                    Flyway.configure().dataSource(url, user, password).schemas(schema).target("4").load().migrate();
                    sql.execute("INSERT INTO users VALUES (1)");
                    sql.execute("INSERT INTO projects VALUES (10)");
                    sql.execute("""
                            INSERT INTO user_notifications (user_id,type,project_id,project_title,session_id,
                                session_mode,session_seq,persona_set_id,event_key,read_at)
                            VALUES (1,'SESSION_REPORT_READY',20,'삭제됨',42,'REAL',3,9,'gone',now()),
                                   (1,'QUESTIONS_READY',10,'유지',NULL,NULL,NULL,8,'kept',NULL)
                            """);
                    orphan = scalar(sql, "SELECT to_jsonb(n)::text FROM user_notifications n WHERE event_key='gone'");
                }
                if (hasOrphan) {
                    // 외래 키 대상이 유일하지 않아 V005가 실패하면 선행 보관도 함께 롤백된다.
                    sql.execute("ALTER TABLE projects DROP CONSTRAINT projects_pkey");
                    org.assertj.core.api.Assertions.assertThatThrownBy(flyway::migrate)
                            .isInstanceOf(org.flywaydb.core.api.FlywayException.class);
                    assertThat(scalar(sql, "SELECT to_regclass('archived_orphan_notifications')")).isNull();
                    assertThat(scalar(sql, "SELECT to_jsonb(n)::text FROM user_notifications n WHERE event_key='gone'"))
                            .isEqualTo(orphan);
                    sql.execute("ALTER TABLE projects ADD PRIMARY KEY (id)");
                }
                flyway.migrate();
                flyway.validate();
                assertThat(flyway.migrate().migrationsExecuted).isZero();
                if (hasOrphan) {
                    assertThat(scalar(sql, "SELECT to_jsonb(n)::text FROM archived_orphan_notifications n"))
                            .isEqualTo(orphan);
                    assertThat(scalar(sql, """
                            SELECT event_key || ':' || project_id || ':' || (payload->>'personaSetId')
                            FROM user_notifications
                            """)).isEqualTo("kept:10:8");
                } else {
                    assertThat(scalar(sql, "SELECT to_regclass('archived_orphan_notifications')")).isNull();
                }
            } finally {
                sql.execute("DROP SCHEMA " + schema + " CASCADE");
            }
        }
    }

    private static String scalar(Statement sql, String query) throws Exception {
        try (ResultSet rows = sql.executeQuery(query)) {
            assertThat(rows.next()).isTrue();
            String value = rows.getString(1);
            assertThat(rows.next()).isFalse();
            return value;
        }
    }
}
