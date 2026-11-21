package com.ptssam.backendapi.domain.user;

import com.ptssam.backendapi.support.TestHttp;
import com.ptssam.backendapi.domain.sessions.service.SessionService;
import com.ptssam.backendapi.domain.user.dto.ChangePasswordRequest;
import com.ptssam.backendapi.domain.user.entity.User;
import com.ptssam.backendapi.domain.user.repository.UserRepository;
import com.ptssam.backendapi.domain.user.service.PasswordChangeService;
import com.ptssam.backendapi.global.security.JwtService;
import com.ptssam.backendapi.global.security.RefreshTokenStore;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Nested;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpMethod;
import org.springframework.http.MediaType;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.TestPropertySource;
import org.springframework.test.web.reactive.server.WebTestClient;
import org.springframework.transaction.ReactiveTransactionManager;
import org.springframework.transaction.reactive.TransactionalOperator;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Mono;
import reactor.core.publisher.Sinks;
import tools.jackson.databind.ObjectMapper;

import java.time.Duration;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.TimeUnit;

import static org.assertj.core.api.Assertions.assertThat;

@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT,
        properties = "app.ws.allowed-origin=http://localhost:5173")
@ActiveProfiles({"local", "test"})
@TestPropertySource("classpath:application-test.properties")
@DisplayName("[API] 회원 · 비밀번호 변경")
class PasswordChangeIntegrationTest {

    private static final Duration TIMEOUT = Duration.ofSeconds(10);
    private static final String ME = "/api/user/me";
    private static final String CHANGE_PASSWORD = ME + "/password";
    private static final String PASSWORD = "Current123!";
    private static final String NEW_PASSWORD = "NewPassword456!";

    @LocalServerPort int port;
    @Autowired UserRepository users;
    @Autowired SessionService sessions;
    @Autowired DatabaseClient database;
    @Autowired JwtService jwt;
    @Autowired RefreshTokenStore refreshTokens;
    @Autowired PasswordEncoder passwordEncoder;
    @Autowired PasswordChangeService passwordChange;
    @Autowired ReactiveTransactionManager transactionManager;
    @Autowired ObjectMapper mapper;

    private final List<String> refreshIds = new ArrayList<>();
    private WebTestClient http;
    private User user;
    private Long projectId;
    private Long sessionId;

    @BeforeEach
    void setUp() {
        http = TestHttp.client(port, TIMEOUT);
        user = users.save(User.builder().email(UUID.randomUUID() + "@example.invalid")
                .name("비밀번호 테스트").password(passwordEncoder.encode(PASSWORD)).build()).block(TIMEOUT);
    }

    @AfterEach
    void cleanUp() {
        if (user == null) return;
        for (String id : refreshIds) {
            refreshTokens.delete(id, user.getId()).block(TIMEOUT);
        }
        if (sessionId != null) {
            database.sql("DELETE FROM sessions WHERE id = :id").bind("id", sessionId).then().block(TIMEOUT);
        }
        if (projectId != null) {
            database.sql("DELETE FROM projects WHERE id = :id").bind("id", projectId).then().block(TIMEOUT);
        }
        users.deleteById(user.getId()).block(TIMEOUT);
    }

    @Nested
    @DisplayName("PATCH /api/user/me/password · 변경·인증 무효화")
    class ChangePassword {

        @Test
        @DisplayName("변경 직후 두 브라우저의 기존 access·refresh를 거부하고 새 로그인과 재발급은 성공한다")
        void invalidatesBothTokensAcrossBrowsers() {
            var first = readTokens(login(PASSWORD));
            var second = readTokens(login(PASSWORD));
            assertThat(second.refresh()).isNotEqualTo(first.refresh());
            me(first.access()).expectStatus().isOk();

            var changed = change(first.access(), PASSWORD, NEW_PASSWORD)
                    .expectStatus().isNoContent().expectBody().isEmpty();
            var cookie = changed.getResponseCookies().getFirst("refreshToken");
            assertThat(cookie.getMaxAge()).isEqualTo(Duration.ZERO);
            assertThat(cookie.getPath()).isEqualTo("/api/user");
            var updated = users.findById(user.getId()).block(TIMEOUT);
            assertThat(updated.getAuthVersion()).isEqualTo(1);
            assertThat(passwordEncoder.matches(NEW_PASSWORD, updated.getPassword())).isTrue();

            for (var tokens : List.of(first, second)) {
                me(tokens.access()).expectStatus().isUnauthorized();
                refresh(tokens.refresh()).expectStatus().isUnauthorized();
            }
            login(PASSWORD).expectStatus().isUnauthorized();

            var fresh = readTokens(login(NEW_PASSWORD));
            assertThat(jwt.validateAccessToken(fresh.access()).authVersion()).isEqualTo(1);
            assertThat(jwt.validateRefreshToken(fresh.refresh()).authVersion()).isEqualTo(1);
            me(fresh.access()).expectStatus().isOk();

            var rotated = readTokens(refresh(fresh.refresh()));
            assertThat(jwt.validateAccessToken(rotated.access()).authVersion()).isEqualTo(1);
            assertThat(jwt.validateRefreshToken(rotated.refresh()).authVersion()).isEqualTo(1);
            me(rotated.access()).expectStatus().isOk();
        }

        @Test
        @DisplayName("토큰·CSRF·현재 비밀번호·새 비밀번호 조건을 확인하고 실패하면 인증 버전을 유지한다")
        void rejectsInvalidRequestsWithoutChangingCredentials() {
            String access = jwt.createAccessToken(user.getId(), 0);
            var body = Map.of("currentPassword", PASSWORD, "newPassword", NEW_PASSWORD);
            csrfRequest(HttpMethod.PATCH, CHANGE_PASSWORD).contentType(MediaType.APPLICATION_JSON)
                    .bodyValue(body).exchange().expectStatus().isUnauthorized();
            http.patch().uri(CHANGE_PASSWORD).headers(h -> h.setBearerAuth(access))
                    .contentType(MediaType.APPLICATION_JSON).bodyValue(body).exchange().expectStatus().isForbidden();
            change(access, "Wrong1234!", NEW_PASSWORD).expectStatus().isUnauthorized();
            change(access, PASSWORD, PASSWORD).expectStatus().isBadRequest();
            change(access, PASSWORD, "short").expectStatus().isBadRequest();
            change(access, PASSWORD, "한".repeat(25)).expectStatus().isBadRequest();

            var unchanged = users.findById(user.getId()).block(TIMEOUT);
            assertThat(unchanged.getAuthVersion()).isZero();
            assertThat(unchanged.getPassword()).isEqualTo(user.getPassword());
            me(access).expectStatus().isOk();
        }

        @Test
        @DisplayName("세션 진행 중에는 변경을 거절하고 세션이 끝나면 변경할 수 있다")
        void refusesWhileSessionIsInProgress() {
            createReadySession();
            assertThat(sessions.start(sessionId, user.getId(), 0).block(TIMEOUT)).isTrue();
            String access = jwt.createAccessToken(user.getId(), 0);

            change(access, PASSWORD, NEW_PASSWORD).expectStatus().isEqualTo(409);
            assertThat(users.findById(user.getId()).block(TIMEOUT).getAuthVersion()).isZero();
            sessions.end(sessionId).block(TIMEOUT);
            change(access, PASSWORD, NEW_PASSWORD).expectStatus().isNoContent();
        }

        @Test
        @DisplayName("같은 비밀번호로 두 요청이 동시에 검증돼도 한 요청만 변경을 저장한다")
        void concurrentChangesIncrementVersionOnce() throws Exception {
            var locked = Sinks.<Void>one();
            var release = Sinks.<Void>one();
            var holdingUser = TransactionalOperator.create(transactionManager)
                    .transactional(users.lockActiveUser(user.getId()).flatMap(id -> {
                        locked.tryEmitEmpty();
                        return release.asMono();
                    })).toFuture();
            CompletableFuture<Integer> first;
            CompletableFuture<Integer> second;
            try {
                locked.asMono().block(TIMEOUT);
                first = changeWhileLocked(NEW_PASSWORD);
                second = changeWhileLocked("Another1234!");
                // 두 요청이 기존 해시를 검증하고 실제 사용자 행 잠금에서 대기한 뒤 풀어 준다.
                var waiting = database.sql("""
                        SELECT COUNT(*) FROM pg_stat_activity
                        WHERE datname = current_database() AND wait_event_type = 'Lock'
                          AND query LIKE 'SELECT id FROM users%FOR UPDATE%'
                        """).mapValue(Long.class).one();
                assertThat(waiting.filter(count -> count >= 2)
                        .repeatWhenEmpty(repeats -> repeats.delayElements(Duration.ofMillis(20)))
                        .block(TIMEOUT)).isEqualTo(2L);
            } finally {
                release.tryEmitEmpty();
            }
            holdingUser.get(TIMEOUT.toSeconds(), TimeUnit.SECONDS);
            int firstStatus = first.get(TIMEOUT.toSeconds(), TimeUnit.SECONDS);
            int secondStatus = second.get(TIMEOUT.toSeconds(), TimeUnit.SECONDS);
            assertThat(List.of(firstStatus, secondStatus)).containsExactlyInAnyOrder(204, 409);
            var updated = users.findById(user.getId()).block(TIMEOUT);
            assertThat(updated.getAuthVersion()).isEqualTo(1);
            assertThat(passwordEncoder.matches(firstStatus == 204 ? NEW_PASSWORD : "Another1234!", updated.getPassword()))
                    .isTrue();
        }
    }

    @Nested
    @DisplayName("세션 접속 · 변경 전 인증 차단")
    class SessionAuthentication {

        @Test
        @DisplayName("비밀번호 변경 전에 발급된 티켓은 핸드셰이크에서 거부한다")
        void rejectsOldTicketBeforeUpgrade() {
            createReadySession();
            String access = jwt.createAccessToken(user.getId(), 0);
            String ticket = ticket(access);
            change(access, PASSWORD, NEW_PASSWORD).expectStatus().isNoContent();

            http.get().uri("/api/ws/sessions/{id}?ticket={ticket}", sessionId, ticket)
                    .header(HttpHeaders.UPGRADE, "websocket")
                    .header(HttpHeaders.ORIGIN, "http://localhost:5173")
                    .exchange().expectStatus().isUnauthorized();
            var fresh = readTokens(login(NEW_PASSWORD));
            assertThat(sessions.consumeTicket(sessionId, ticket(fresh.access())).block(TIMEOUT))
                    .isEqualTo(new SessionService.TicketOwner(user.getId(), 1));
        }

        @Test
        @DisplayName("티켓 검증 직후 비밀번호가 바뀌면 이전 버전으로 세션을 시작할 수 없다")
        void rejectsSessionStartWithAlreadyConsumedTicket() {
            createReadySession();
            String access = jwt.createAccessToken(user.getId(), 0);
            var owner = sessions.consumeTicket(sessionId, ticket(access)).block(TIMEOUT);

            change(access, PASSWORD, NEW_PASSWORD).expectStatus().isNoContent();
            assertThat(sessions.start(sessionId, owner.userId(), owner.authVersion()).block(TIMEOUT)).isFalse();
            assertThat(sessions.start(sessionId, user.getId(), 1).block(TIMEOUT)).isTrue();
        }
    }

    private CompletableFuture<Integer> changeWhileLocked(String replacement) {
        return passwordChange.changePassword(user.getId(), 0, new ChangePasswordRequest(PASSWORD, replacement))
                .thenReturn(204)
                .onErrorResume(ResponseStatusException.class, error -> Mono.just(error.getStatusCode().value()))
                .toFuture();
    }

    private void createReadySession() {
        projectId = database.sql("INSERT INTO projects (user_id, title, status) VALUES (:id, '테스트', 'READY') RETURNING id")
                .bind("id", user.getId()).mapValue(Long.class).one().block(TIMEOUT);
        // 기존 READY 세션을 준비해 인증 변경·탈퇴와 세션 시작의 경합을 검증한다.
        sessionId = database.sql("INSERT INTO sessions (project_id, user_id) VALUES (:project, :owner) RETURNING id")
                .bind("project", projectId).bind("owner", user.getId()).mapValue(Long.class).one().block(TIMEOUT);
    }

    private String ticket(String access) {
        var response = csrfRequest(HttpMethod.POST, "/api/ws/sessions/" + sessionId + "/ticket")
                .headers(h -> h.setBearerAuth(access)).exchange()
                .expectStatus().isOk().expectBody().returnResult();
        return mapper.readTree(response.getResponseBody()).path("data").path("ticket").asString();
    }

    private WebTestClient.ResponseSpec change(String access, String current, String replacement) {
        return csrfRequest(HttpMethod.PATCH, CHANGE_PASSWORD).headers(h -> h.setBearerAuth(access))
                .contentType(MediaType.APPLICATION_JSON)
                .bodyValue(Map.of("currentPassword", current, "newPassword", replacement)).exchange();
    }

    private WebTestClient.ResponseSpec me(String access) {
        return http.get().uri(ME).headers(h -> h.setBearerAuth(access)).exchange();
    }

    private WebTestClient.ResponseSpec login(String password) {
        return csrfRequest(HttpMethod.POST, "/api/user/login").contentType(MediaType.APPLICATION_JSON)
                .bodyValue(Map.of("email", user.getEmail(), "password", password)).exchange();
    }

    private WebTestClient.ResponseSpec refresh(String token) {
        return csrfRequest(HttpMethod.POST, "/api/user/refresh").cookie("refreshToken", token).exchange();
    }

    private BrowserTokens readTokens(WebTestClient.ResponseSpec response) {
        var result = response.expectStatus().isOk().expectBody().returnResult();
        var access = mapper.readTree(result.getResponseBody()).path("data").path("accessToken").asString();
        var refresh = result.getResponseCookies().getFirst("refreshToken").getValue();
        refreshIds.add(jwt.validateRefreshToken(refresh).tokenId());
        return new BrowserTokens(access, refresh);
    }

    private WebTestClient.RequestBodySpec csrfRequest(HttpMethod method, String path) {
        var csrf = http.get().uri("/api/user/csrf").exchange().expectStatus().isOk().expectBody().returnResult();
        var data = mapper.readTree(csrf.getResponseBody()).path("data");
        return http.method(method).uri(path)
                .cookie("XSRF-TOKEN", csrf.getResponseCookies().getFirst("XSRF-TOKEN").getValue())
                .header(data.path("headerName").asString(), data.path("token").asString());
    }

    private record BrowserTokens(String access, String refresh) {}
}
