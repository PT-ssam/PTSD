package com.ptssam.backendapi.global.config;

import com.ptssam.backendapi.domain.user.dto.LoginRequest;
import com.ptssam.backendapi.domain.user.service.UserService;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.context.ApplicationContext;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.test.annotation.DirtiesContext;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.TestPropertySource;
import org.springframework.transaction.ReactiveTransactionManager;

import java.time.Duration;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CopyOnWriteArrayList;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

@SpringBootTest(properties = {"spring.sql.init.data-locations=", "aws.s3.enabled=false", "app.dev-seed.enabled=true"})
@ActiveProfiles({"local", "test"})
@TestPropertySource("classpath:application-test.properties")
@DirtiesContext(classMode = DirtiesContext.ClassMode.AFTER_CLASS)
@DisplayName("[저장소] 개발 계정 · 초기 데이터 생성")
class DevelopmentSeedIntegrationTest {
    private static final Duration TIMEOUT = Duration.ofSeconds(15);
    private static final String PASSWORD = "Test1234!";
    private static final String ADMIN_PASSWORD = "Admin5678!";
    private static final String EMAILS = "('user1@ptsd.demo', 'user2@ptsd.demo', 'user3@ptsd.demo', 'admin1@ptsd.demo')";

    @Autowired DatabaseClient database;
    @Autowired ReactiveTransactionManager manager;
    @Autowired PasswordEncoder encoder;
    @Autowired UserService users;
    @Autowired ApplicationContext context;

    @BeforeEach
    void setUp() {
        assertThat(database.sql("SELECT current_database()").mapValue(String.class).one().block(TIMEOUT))
                .isEqualTo("ptssam_test");
        cleanUp();
    }

    @AfterEach
    void cleanUp() {
        sql("ALTER TABLE users DROP CONSTRAINT IF EXISTS development_seed_reject_admin");
        sql("DELETE FROM projects WHERE user_id IN (SELECT id FROM users WHERE email IN " + EMAILS + ")");
        sql("DELETE FROM users WHERE email IN " + EMAILS);
    }

    @Test
    @DisplayName("시작 빈이 제외된 test에서 직접 실행하면 4계정 로그인과 USER의 READY 프로젝트를 만든다")
    void createsAccountsAndProjectsWithNonBlockingHashing() {
        assertThat(context.getBeansOfType(DevelopmentSeedConfig.class)).isEmpty();
        assertThat(context.containsBean("developmentSeedRunner")).isFalse();
        List<String> hashingThreads = new CopyOnWriteArrayList<>();
        PasswordEncoder recordingEncoder = new PasswordEncoder() {
            public String encode(CharSequence raw) {
                hashingThreads.add(Thread.currentThread().getName());
                return encoder.encode(raw);
            }
            public boolean matches(CharSequence raw, String hash) { return encoder.matches(raw, hash); }
        };
        new DevelopmentSeedConfig(database, manager, recordingEncoder, PASSWORD, ADMIN_PASSWORD).seed().block(TIMEOUT);
        assertThat(hashingThreads).hasSize(4).allMatch(name -> name.startsWith("boundedElastic-"));
        for (String email : List.of("user1@ptsd.demo", "user2@ptsd.demo", "user3@ptsd.demo", "admin1@ptsd.demo")) {
            boolean admin = email.startsWith("admin");
            var user = users.authenticate(new LoginRequest(email, admin ? ADMIN_PASSWORD : PASSWORD)).block(TIMEOUT);
            assertThat(user).isNotNull();
            assertThat(database.sql("SELECT CAST(role AS text) FROM users WHERE id = :id")
                    .bind("id", user.getId()).mapValue(String.class).one().block(TIMEOUT))
                    .isEqualTo(admin ? "ADMIN" : "USER");
            assertThat(encoder.matches(admin ? ADMIN_PASSWORD : PASSWORD, user.getPassword())).isTrue();
            assertThat(count("SELECT count(*) FROM projects WHERE status = 'READY' AND user_id = " + user.getId()))
                    .isEqualTo(admin ? 0 : 1);
        }
        assertThat(count("SELECT count(*) FROM users WHERE email IN " + EMAILS)).isEqualTo(4);
    }

    @Test
    @DisplayName("재실행은 변경된 비밀번호·역할·인증 버전을 보존하며 삭제한 프로젝트도 재생성하지 않는다")
    void rerunPreservesExistingAccountsAndProjects() {
        seed(PASSWORD, ADMIN_PASSWORD);
        sql("UPDATE users SET role = CASE WHEN role = 'ADMIN' THEN 'USER'::user_role ELSE 'ADMIN'::user_role END, "
                + "password = 'existing-password-hash', auth_version = 7 WHERE email IN " + EMAILS);
        var before = accounts();
        var projects = projects();
        seed("Changed123!", "ChangedAdmin123!");
        assertThat(accounts()).isEqualTo(before);
        assertThat(projects()).isEqualTo(projects);
        sql("DELETE FROM projects WHERE user_id IN (SELECT id FROM users WHERE email = 'user1@ptsd.demo')");
        seed(PASSWORD, ADMIN_PASSWORD);
        assertThat(count("SELECT count(*) FROM projects WHERE user_id IN (SELECT id FROM users WHERE email IN " + EMAILS + ")"))
                .isEqualTo(2);
    }

    @Test
    @DisplayName("관리자 삽입이 실패하면 먼저 만든 일반 계정과 프로젝트를 모두 롤백한다")
    void rollsBackEarlierWritesWhenLaterInsertFails() {
        sql("ALTER TABLE users ADD CONSTRAINT development_seed_reject_admin CHECK (email <> 'admin1@ptsd.demo')");
        assertThatThrownBy(() -> seed(PASSWORD, ADMIN_PASSWORD)).isInstanceOf(RuntimeException.class);
        assertThat(accounts()).isEmpty();
        assertThat(projects()).isEmpty();
    }

    @Test
    @DisplayName("UTF-8 72바이트 경계 비밀번호를 허용하고 탈퇴 계정은 보존하며 새 계정을 만든다")
    void supportsByteBoundaryAndSoftDeletedEmails() {
        seed(PASSWORD, ADMIN_PASSWORD);
        sql("UPDATE users SET deleted_at = CURRENT_TIMESTAMP WHERE email = 'user1@ptsd.demo'");
        seed("한".repeat(24), "a".repeat(72));
        assertThat(users.authenticate(new LoginRequest("user1@ptsd.demo", "한".repeat(24))).block(TIMEOUT))
                .isNotNull();
        assertThat(count("SELECT count(*) FROM users WHERE email = 'user1@ptsd.demo'")).isEqualTo(2);
        assertThat(count("SELECT count(*) FROM projects p JOIN users u ON p.user_id = u.id WHERE u.email IN " + EMAILS))
                .isEqualTo(4);
    }

    private void seed(String password, String adminPassword) {
        new DevelopmentSeedConfig(database, manager, encoder, password, adminPassword).seed().block(TIMEOUT);
    }

    private List<Map<String, Object>> accounts() {
        return database.sql("SELECT * FROM users WHERE email IN " + EMAILS + " ORDER BY id").fetch().all().collectList().block(TIMEOUT);
    }

    private List<Map<String, Object>> projects() {
        return database.sql("SELECT * FROM projects WHERE user_id IN (SELECT id FROM users WHERE email IN " + EMAILS + ") ORDER BY id")
                .fetch().all().collectList().block(TIMEOUT);
    }

    private long count(String query) { return database.sql(query).mapValue(Long.class).one().block(TIMEOUT); }
    private void sql(String query) { database.sql(query).then().block(TIMEOUT); }
}
