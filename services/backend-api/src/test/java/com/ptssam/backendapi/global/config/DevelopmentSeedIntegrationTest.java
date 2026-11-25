package com.ptssam.backendapi.global.config;

import com.ptssam.backendapi.domain.user.dto.LoginRequest;
import com.ptssam.backendapi.domain.user.service.UserService;
import com.ptssam.backendapi.global.security.JwtService;
import com.ptssam.backendapi.support.TestHttp;
import tools.jackson.databind.ObjectMapper;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.context.ApplicationContext;
import org.springframework.core.io.ClassPathResource;
import org.springframework.r2dbc.connection.init.ResourceDatabasePopulator;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.test.annotation.DirtiesContext;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.TestPropertySource;
import org.springframework.transaction.ReactiveTransactionManager;
import org.springframework.transaction.reactive.TransactionalOperator;

import java.time.Duration;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CopyOnWriteArrayList;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT, properties = {"spring.sql.init.data-locations=", "aws.s3.enabled=false", "app.dev-seed.enabled=true"})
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
    @Autowired JwtService jwt;
    @Autowired ObjectMapper mapper;
    @LocalServerPort int port;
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
        deleteProjects("SELECT id FROM users WHERE email IN " + EMAILS);
        sql("DELETE FROM users WHERE email IN " + EMAILS);
    }

    @Test
    @DisplayName("일반 계정 세 명은 최초 구성 전원으로 기본 세션을 만들고 관리자는 프로젝트 없이 로그인한다")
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
        var fields = database.sql("""
                SELECT code FROM persona_fields WHERE is_active ORDER BY persona_field_id
                """).mapValue(String.class).all().collectList().block(TIMEOUT);
        assertThat(fields).containsExactly("FINANCE", "TECHNOLOGY", "SECURITY", "DOMAIN", "OPERATIONS");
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
            if (!admin) assertReadySession(user.getId());
        }
        assertThat(count("SELECT count(*) FROM users WHERE email IN " + EMAILS)).isEqualTo(4);
    }

    @Test
    @DisplayName("기본 심사위원 직책을 확정된 표시명과 순서로 초기화한다")
    void seedsAgreedPositionLabels() {
        var rows = database.sql("""
                SELECT code, name FROM persona_positions WHERE is_active ORDER BY persona_position_id
                """).fetch().all().collectList().block(TIMEOUT);
        assertThat(rows).containsExactly(
                Map.of("code", "PRACTITIONER", "name", "실무진"),
                Map.of("code", "TEAM_LEAD", "name", "팀장"),
                Map.of("code", "C_LEVEL", "name", "임원"),
                Map.of("code", "PROFESSOR", "name", "대학교수"));
    }

    @Test
    @DisplayName("직책 시드를 두 번 적용해도 기존 페르소나는 같은 직책을 참조한다")
    void renamesExistingPositionsWithoutChangingPersonaReferences() {
        var migration = new ResourceDatabasePopulator(
                new ClassPathResource("fixtures/legacy-db/032-seed-persona-positions.sql"));
        var apply = database.inConnection(migration::populate);
        TransactionalOperator.create(manager).execute(transaction -> {
            // 카탈로그의 기존 이름과 테스트 데이터는 이 트랜잭션 안에서만 변경한다.
            transaction.setRollbackOnly();
            return database.sql("""
                    UPDATE persona_positions SET name = CASE code WHEN 'TEAM_LEAD' THEN '팀장급' ELSE 'C-level' END
                    WHERE code IN ('TEAM_LEAD', 'C_LEVEL')
                    """).then()
                    .then(database.sql("""
                            INSERT INTO users(email, password, name) VALUES ('position-migration@example.invalid', 'unused', '테스트')
                            RETURNING id
                            """).mapValue(Long.class).one())
                    .flatMap(ownerId -> database.sql("""
                            INSERT INTO projects(user_id, title) VALUES (:owner, '기존 프로젝트') RETURNING id
                            """).bind("owner", ownerId).mapValue(Long.class).one())
                    .flatMap(projectId -> database.sql("""
                            INSERT INTO personas(project_id, name, persona_position_id,
                                persona_field_id, persona_gender_id, persona_affinity_id)
                            SELECT :project, pos.code, pos.persona_position_id, f.persona_field_id,
                                   g.persona_gender_id, a.persona_affinity_id
                            FROM persona_positions pos, persona_fields f, persona_genders g, persona_affinities a
                            WHERE pos.code IN ('TEAM_LEAD', 'C_LEVEL') AND f.code = 'FINANCE'
                              AND g.code = 'MALE' AND a.code = 'NEUTRAL'
                            RETURNING name, persona_position_id
                            """).bind("project", projectId).fetch().all()
                            .collectMap(row -> (String) row.get("name"), row -> (Long) row.get("persona_position_id"))
                            .flatMap(ids -> {
                                assertThat(ids).containsOnlyKeys("TEAM_LEAD", "C_LEVEL");
                                return apply.then(apply).thenMany(database.sql("""
                                        SELECT p.name AS persona, p.persona_position_id, pos.code, pos.name FROM personas p
                                        JOIN persona_positions pos USING (persona_position_id)
                                        WHERE p.project_id = :project
                                        """).bind("project", projectId).fetch().all()).collectList()
                                        .doOnNext(rows -> assertThat(rows).containsExactlyInAnyOrder(
                                                Map.of("persona", "TEAM_LEAD", "persona_position_id", ids.get("TEAM_LEAD"),
                                                        "code", "TEAM_LEAD", "name", "팀장"),
                                                Map.of("persona", "C_LEVEL", "persona_position_id", ids.get("C_LEVEL"),
                                                        "code", "C_LEVEL", "name", "임원")));
                            }));
        }).single().block(TIMEOUT);
    }

    @Test
    @DisplayName("재실행은 변경된 비밀번호·역할·인증 버전을 보존하며 삭제한 프로젝트도 재생성하지 않는다")
    void rerunPreservesExistingAccountsAndProjects() {
        seed(PASSWORD, ADMIN_PASSWORD);
        sql("UPDATE users SET role = CASE WHEN role = 'ADMIN' THEN 'USER'::user_role ELSE 'ADMIN'::user_role END, "
                + "password = 'existing-password-hash', auth_version = 7 WHERE email IN " + EMAILS);
        var before = accounts();
        var projects = projects();
        var generation = generationCounts();
        seed("Changed123!", "ChangedAdmin123!");
        assertThat(accounts()).isEqualTo(before);
        assertThat(projects()).isEqualTo(projects);
        assertThat(generationCounts()).isEqualTo(generation);
        deleteProjects("SELECT id FROM users WHERE email = 'user1@ptsd.demo'");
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

    @Test
    @DisplayName("기존 일반 계정의 준비 중 프로젝트에는 최초 구성이나 위원을 추가하지 않는다")
    void skipsExistingProjectWithoutPersonas() {
        sql("INSERT INTO users(email,password,name) VALUES ('user1@ptsd.demo','existing-hash','기존 사용자')");
        sql("""
                INSERT INTO projects(user_id,title,status)
                SELECT id,'기존 프로젝트','PROCESSING' FROM users WHERE email='user1@ptsd.demo'
                """);
        var original = projects().getFirst();
        seed(PASSWORD, ADMIN_PASSWORD);
        assertThat(projects()).contains(original);
        long userId = (Long) original.get("user_id");
        long project = (Long) original.get("id");
        assertThat(count("SELECT count(*) FROM projects WHERE user_id=" + userId)).isOne();
        assertThat(count("SELECT count(*) FROM persona_sets WHERE project_id=" + project)).isZero();
        assertThat(count("SELECT count(*) FROM personas WHERE project_id=" + project)).isZero();
    }

    private void assertReadySession(long userId) {
        var project = database.sql("""
                SELECT p.id, s.persona_set_id FROM projects p
                JOIN persona_sets s ON s.persona_set_id=p.initial_persona_set_id AND s.project_id=p.id
                JOIN persona_generation_jobs j USING (persona_set_id)
                WHERE p.user_id=:u AND p.status='READY' AND j.status='SUCCEEDED' AND j.completed_at IS NOT NULL
                """).bind("u", userId).fetch().one().block(TIMEOUT);
        assertThat(project).as("소유 프로젝트의 공개 구성과 완료된 생성 작업").isNotNull();
        long projectId = (Long) project.get("id");
        long set = (Long) project.get("persona_set_id");
        var members = database.sql("""
                SELECT m.persona_id FROM persona_set_members m JOIN personas p USING (persona_id)
                JOIN persona_positions pos USING (persona_position_id)
                JOIN persona_genders g USING (persona_gender_id)
                JOIN persona_affinities a USING (persona_affinity_id)
                WHERE m.persona_set_id=:s AND p.project_id=:p AND p.prompt ~ '[^[:space:]]'
                  AND pos.code='PRACTITIONER' AND g.code='MALE' AND a.code='NEUTRAL'
                  AND EXISTS (SELECT 1 FROM questions q WHERE q.persona_id=p.persona_id
                              AND q.question_text ~ '[^[:space:]]')
                """).bind("s", set).bind("p", projectId).mapValue(Long.class).all().collectList().block(TIMEOUT);
        assertThat(members).as("프롬프트와 질문을 가진 같은 프로젝트의 위원").hasSize(5).doesNotHaveDuplicates();
        assertThat(count("SELECT count(*) FROM persona_set_members WHERE persona_set_id=" + set)).isEqualTo(5);
        var specialties = database.sql("""
                SELECT f.code || ':' || s.name
                FROM project_persona_specialties s JOIN persona_fields f USING (persona_field_id)
                WHERE s.project_id=:p AND s.is_active
                """).bind("p", projectId).mapValue(String.class).all().collectList().block(TIMEOUT);
        assertThat(specialties).hasSize(19).contains(
                "TECHNOLOGY:아키텍처", "SECURITY:정보보호 관리", "OPERATIONS:장애 대응");

        var client = TestHttp.client(port, TIMEOUT);
        var csrf = client.get().uri("/api/user/csrf").exchange().expectStatus().isOk().expectBody().returnResult();
        var token = mapper.readTree(csrf.getResponseBody()).path("data");
        var access = jwt.createAccessToken(userId, 0);
        var response = client.post().uri("/api/sessions")
                .cookie("XSRF-TOKEN", csrf.getResponseCookies().getFirst("XSRF-TOKEN").getValue())
                .header(token.path("headerName").asString(), token.path("token").asString())
                .headers(h -> h.setBearerAuth(access)).bodyValue(Map.of("projectId", projectId))
                .exchange().expectStatus().isCreated().expectBody().returnResult();
        long sessionId = Long.parseLong(mapper.readTree(response.getResponseBody()).path("data").path("sessionId").asString());
        var participants = database.sql("""
                SELECT sp.persona_id FROM sessions s JOIN session_personas sp ON sp.session_id=s.id
                WHERE s.id=:id AND s.user_id=:u AND s.project_id=:p AND s.persona_set_id=:s
                  AND s.mode='PRACTICE' AND s.status='READY'
                """).bind("id", sessionId).bind("u", userId).bind("p", projectId).bind("s", set)
                .mapValue(Long.class).all().collectList().block(TIMEOUT);
        assertThat(participants).containsExactlyInAnyOrderElementsOf(members);
    }

    private List<Map<String, Object>> generationCounts() {
        return database.sql("""
                SELECT p.id,
                    (SELECT count(*) FROM persona_sets WHERE project_id=p.id) AS sets,
                    (SELECT count(*) FROM personas WHERE project_id=p.id) AS people,
                    (SELECT count(*) FROM persona_set_members JOIN persona_sets USING (persona_set_id)
                     WHERE project_id=p.id) AS members,
                    (SELECT count(*) FROM persona_generation_jobs JOIN persona_sets USING (persona_set_id)
                     WHERE project_id=p.id) AS jobs,
                    (SELECT count(*) FROM questions JOIN personas USING (persona_id) WHERE project_id=p.id) AS questions
                FROM projects p JOIN users u ON u.id=p.user_id WHERE u.email IN
                """ + EMAILS + " ORDER BY p.id").fetch().all().collectList().block(TIMEOUT);
    }

    private void deleteProjects(String owners) {
        String projects = "(SELECT id FROM projects WHERE user_id IN (" + owners + "))";
        String sets = "(SELECT persona_set_id FROM persona_sets WHERE project_id IN " + projects + ")";
        sql("DELETE FROM session_personas WHERE session_id IN (SELECT id FROM sessions WHERE project_id IN " + projects + ")");
        sql("DELETE FROM sessions WHERE project_id IN " + projects);
        sql("UPDATE projects SET initial_persona_set_id=NULL WHERE id IN " + projects);
        sql("DELETE FROM questions WHERE persona_id IN (SELECT persona_id FROM personas WHERE project_id IN " + projects + ")");
        sql("DELETE FROM persona_set_members WHERE persona_set_id IN " + sets);
        sql("DELETE FROM persona_generation_jobs WHERE persona_set_id IN " + sets);
        sql("DELETE FROM persona_sets WHERE project_id IN " + projects);
        sql("DELETE FROM personas WHERE project_id IN " + projects);
        sql("DELETE FROM project_persona_specialties WHERE project_id IN " + projects);
        sql("DELETE FROM projects WHERE id IN " + projects);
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
