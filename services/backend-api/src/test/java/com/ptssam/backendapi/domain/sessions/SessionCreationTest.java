package com.ptssam.backendapi.domain.sessions;

import com.ptssam.backendapi.global.security.JwtService;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.http.MediaType;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.TestPropertySource;
import org.springframework.test.web.reactive.server.WebTestClient;
import tools.jackson.databind.ObjectMapper;

import java.time.Duration;
import java.util.Map;

import static org.assertj.core.api.Assertions.assertThat;

@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT, properties =
        "spring.sql.init.data-locations=classpath:db/local/session-seed.sql")
@ActiveProfiles({"local", "test"})
@TestPropertySource("classpath:application-test.properties")
@DisplayName("POST /api/sessions")
class SessionCreationTest {

    private static final Duration TIMEOUT = Duration.ofSeconds(10);
    private static final long OWN_PROJECT = 1L;

    @Autowired DatabaseClient database;
    @Autowired JwtService jwtService;
    @Autowired ObjectMapper mapper;
    @LocalServerPort int port;

    private WebTestClient client;
    private long userId;
    private String accessToken;

    @BeforeEach
    void setUp() {
        client = WebTestClient.bindToServer().baseUrl("http://localhost:" + port)
                .responseTimeout(TIMEOUT).build();
        userId = database.sql("SELECT user_id FROM projects WHERE id = :projectId")
                .bind("projectId", OWN_PROJECT).mapValue(Long.class).one().block(TIMEOUT);
        accessToken = jwtService.createAccessToken(userId, 0);
    }

    @Test
    @DisplayName("소유한 READY 프로젝트에 세션을 생성하고 ID를 반환한다")
    void createsReadySession() {
        var response = create(Map.of("projectId", OWN_PROJECT), accessToken)
                .expectStatus().isCreated()
                .expectBody().jsonPath("$.data.sessionId").isNotEmpty().returnResult();
        // 응답의 ID가 실제 저장된 세션을 가리키는지 확인한다.
        var sessionId = Long.parseLong(mapper.readTree(response.getResponseBody())
                .path("data").path("sessionId").asString());

        var stored = database.sql("""
                SELECT project_id, user_id, status::text AS status
                FROM sessions WHERE id = :sessionId
                """)
                .bind("sessionId", sessionId)
                .map((row, metadata) -> new StoredSession(
                        row.get("project_id", Long.class),
                        row.get("user_id", Long.class),
                        row.get("status", String.class)))
                .one().block(TIMEOUT);

        assertThat(stored).isEqualTo(new StoredSession(OWN_PROJECT, userId, "READY"));
    }

    @ParameterizedTest
    @ValueSource(longs = {2L, Long.MAX_VALUE})
    @DisplayName("다른 사용자 소유 또는 없는 프로젝트에는 404를 반환한다")
    void hidesUnavailableProject(long projectId) {
        create(Map.of("projectId", projectId), accessToken)
                .expectStatus().isNotFound()
                .expectBody().jsonPath("$.message").isEqualTo("프로젝트를 찾을 수 없습니다.");
    }

    @Test
    @DisplayName("소유한 프로젝트라도 준비 전이면 409를 반환한다")
    void rejectsProjectThatIsNotReady() {
        long projectId = database.sql("""
                INSERT INTO projects (user_id, title) VALUES (:userId, '준비 중')
                RETURNING id
                """).bind("userId", userId).mapValue(Long.class).one().block(TIMEOUT);

        create(Map.of("projectId", projectId), accessToken)
                .expectStatus().isEqualTo(409);
    }

    @Test
    @DisplayName("삭제된 프로젝트에는 404를 반환한다")
    void hidesDeletedProject() {
        long projectId = database.sql("""
                INSERT INTO projects (user_id, title, status, deleted_at)
                VALUES (:userId, '삭제됨', 'READY', CURRENT_TIMESTAMP)
                RETURNING id
                """).bind("userId", userId).mapValue(Long.class).one().block(TIMEOUT);

        create(Map.of("projectId", projectId), accessToken).expectStatus().isNotFound();
    }

    @ParameterizedTest
    @ValueSource(strings = {"{}", "{\"projectId\":0}"})
    @DisplayName("프로젝트 ID가 빠졌거나 양수가 아니면 400을 반환한다")
    void rejectsInvalidProjectId(String body) {
        create(mapper.readTree(body), accessToken).expectStatus().isBadRequest();
    }

    @Test
    @DisplayName("액세스 토큰이 없으면 401을 반환한다")
    void requiresAuthentication() {
        create(Map.of("projectId", OWN_PROJECT), null).expectStatus().isUnauthorized();
    }

    private WebTestClient.ResponseSpec create(Object body, String token) {
        var csrf = client.get().uri("/api/user/csrf").exchange()
                .expectStatus().isOk().expectBody().returnResult();
        var csrfData = mapper.readTree(csrf.getResponseBody()).path("data");

        var request = client.post().uri("/api/sessions")
                .contentType(MediaType.APPLICATION_JSON)
                .cookie("XSRF-TOKEN", csrf.getResponseCookies().getFirst("XSRF-TOKEN").getValue())
                .header(csrfData.path("headerName").asString(), csrfData.path("token").asString());
        if (token != null) {
            request.headers(headers -> headers.setBearerAuth(token));
        }
        return request.bodyValue(body).exchange();
    }

    private record StoredSession(long projectId, long userId, String status) {}
}
