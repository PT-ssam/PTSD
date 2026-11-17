package com.ptssam.backendapi.domain.sessions;

import com.ptssam.backendapi.domain.sessions.entity.SessionStatus;
import com.ptssam.backendapi.global.security.JwtService;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Named;
import org.junit.jupiter.api.Nested;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.MethodSource;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.data.redis.core.ReactiveStringRedisTemplate;
import org.springframework.http.HttpHeaders;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.TestPropertySource;
import org.springframework.test.web.reactive.server.WebTestClient;
import tools.jackson.databind.ObjectMapper;

import java.time.Duration;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.util.UUID;
import java.util.stream.Stream;

import static org.assertj.core.api.Assertions.assertThat;

@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT, properties =
        "spring.sql.init.data-locations=classpath:db/local/session-seed.sql")
@ActiveProfiles({"local", "test"})
@TestPropertySource("classpath:application-test.properties")
@DisplayName("[API] 세션 접속 티켓 · POST /api/ws/sessions/{sessionId}/ticket")
class SessionTicketTest {

    private static final Duration TIMEOUT = Duration.ofSeconds(10);
    private static final long OWN_PROJECT = 1L;
    private static final long OTHER_PROJECT = 2L;
    private static final String TICKET_PATH = "/api/ws/sessions/{sessionId}/ticket";

    @Autowired DatabaseClient database;
    @Autowired ReactiveStringRedisTemplate redis;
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

    @Nested
    @DisplayName("티켓 발급 · Redis 저장·유효 기간")
    class Issuance {

        @Test
        @DisplayName("소유한 READY 세션의 티켓을 Redis에 30초간 저장한다")
        void issuesTicketWithTtl() {
            // 프로젝트 ID와 다른 세션 ID로 조회해야 성공한다.
            long sessionId = insertSession(101L, OWN_PROJECT, SessionStatus.READY);
            var before = OffsetDateTime.now(ZoneOffset.UTC);
            var response = requestTicket(sessionId, accessToken)
                    .expectStatus().isOk()
                    .expectHeader().valueEquals(HttpHeaders.CACHE_CONTROL, "no-store")
                    .expectBody().returnResult();
            var data = mapper.readTree(response.getResponseBody()).path("data");
            String ticket = data.path("ticket").asString();
            String key = "ptssam:session:" + sessionId + ":ticket:" + ticket;
            try {
                assertThat(UUID.fromString(ticket).toString()).isEqualTo(ticket);
                assertThat(OffsetDateTime.parse(data.path("expiresAt").asString()))
                        .isBetween(before.plusSeconds(30), OffsetDateTime.now(ZoneOffset.UTC).plusSeconds(30));
                assertThat(redis.opsForValue().get(key).block(TIMEOUT)).isEqualTo(Long.toString(userId));
                assertThat(redis.getExpire(key).block(TIMEOUT))
                        .isBetween(Duration.ofSeconds(20), Duration.ofSeconds(30));
            } finally {
                redis.delete(key).block(TIMEOUT);
            }
        }
    }

    @Nested
    @DisplayName("세션 소유권·존재·상태 검증")
    class SessionValidation {

        @Test
        @DisplayName("다른 사용자 소유의 세션에는 404를 반환한다")
        void hidesOtherUsersSession() {
            long sessionId = insertSession(102L, OTHER_PROJECT, SessionStatus.READY);
            requestTicket(sessionId, accessToken).expectStatus().isNotFound()
                    .expectBody().jsonPath("$.message").isEqualTo("세션을 찾을 수 없습니다.");
        }

        @Test
        @DisplayName("존재하지 않는 세션에는 404를 반환한다")
        void hidesMissingSession() {
            requestTicket(Long.MAX_VALUE, accessToken).expectStatus().isNotFound();
        }

        @Test
        @DisplayName("삭제된 프로젝트의 세션에는 404를 반환한다")
        void hidesSessionOfDeletedProject() {
            long projectId = database.sql("""
                    INSERT INTO projects (user_id, title, status, deleted_at)
                    VALUES (:userId, '삭제됨', 'READY', CURRENT_TIMESTAMP)
                    RETURNING id
                    """).bind("userId", userId).mapValue(Long.class).one().block(TIMEOUT);
            long sessionId = insertSession(103L, projectId, SessionStatus.READY);
            requestTicket(sessionId, accessToken).expectStatus().isNotFound();
        }

        @Test
        @DisplayName("종료된 세션에는 409를 반환한다")
        void rejectsEndedSession() {
            long sessionId = insertSession(104L, OWN_PROJECT, SessionStatus.ENDED);
            requestTicket(sessionId, accessToken).expectStatus().isEqualTo(409)
                    .expectBody().jsonPath("$.message").isEqualTo("접속할 수 없는 세션 상태입니다.");
        }
    }

    @Nested
    @DisplayName("입력·인증·CSRF 검증")
    class RequestValidation {

        @ParameterizedTest(name = "{index}. {0}")
        @MethodSource("com.ptssam.backendapi.domain.sessions.SessionTicketTest#invalidSessionIdCases")
        @DisplayName("세션 ID가 양의 정수가 아니면 400을 반환한다")
        void rejectsInvalidSessionId(String sessionId) {
            requestTicket(sessionId, accessToken).expectStatus().isBadRequest();
        }

        @Test
        @DisplayName("액세스 토큰이 없으면 401을 반환한다")
        void requiresAuthentication() {
            requestTicket(101L, null).expectStatus().isUnauthorized();
        }

        @Test
        @DisplayName("CSRF 토큰이 없으면 403을 반환한다")
        void requiresCsrf() {
            client.post().uri(TICKET_PATH, 101L).headers(headers -> headers.setBearerAuth(accessToken))
                    .exchange().expectStatus().isForbidden();
        }
    }

    private long insertSession(long sessionId, long projectId, SessionStatus status) {
        return database.sql("""
                INSERT INTO sessions (id, project_id, user_id, status)
                SELECT :sessionId, id, user_id, CAST(:status AS session_status)
                FROM projects WHERE id = :projectId
                RETURNING id
                """)
                .bind("sessionId", sessionId)
                .bind("projectId", projectId)
                .bind("status", status.name())
                .mapValue(Long.class).one().block(TIMEOUT);
    }

    private WebTestClient.ResponseSpec requestTicket(Object sessionId, String token) {
        var csrf = client.get().uri("/api/user/csrf").exchange()
                .expectStatus().isOk().expectBody().returnResult();
        var csrfData = mapper.readTree(csrf.getResponseBody()).path("data");

        var request = client.post().uri(TICKET_PATH, sessionId)
                .cookie("XSRF-TOKEN", csrf.getResponseCookies().getFirst("XSRF-TOKEN").getValue())
                .header(csrfData.path("headerName").asString(), csrfData.path("token").asString());
        if (token != null) {
            request.headers(headers -> headers.setBearerAuth(token));
        }
        return request.exchange();
    }

    static Stream<Named<String>> invalidSessionIdCases() {
        return Stream.of(
                Named.of("세션 ID 0", "0"),
                Named.of("숫자가 아닌 세션 ID", "not-a-number"));
    }
}
