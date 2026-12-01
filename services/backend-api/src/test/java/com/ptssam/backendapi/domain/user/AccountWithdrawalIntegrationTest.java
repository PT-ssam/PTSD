package com.ptssam.backendapi.domain.user;

import com.ptssam.backendapi.support.TestHttp;
import com.ptssam.backendapi.support.SessionFixtures;
import com.ptssam.backendapi.domain.sessions.dto.SessionStartData;
import com.ptssam.backendapi.domain.sessions.entity.SessionMode;
import com.ptssam.backendapi.domain.sessions.service.SessionService;
import com.ptssam.backendapi.domain.user.entity.User;
import com.ptssam.backendapi.domain.user.repository.UserRepository;
import com.ptssam.backendapi.domain.user.service.AccountWithdrawalService;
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
import org.springframework.http.HttpStatus;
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
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.TimeUnit;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT,
        properties = "app.ws.allowed-origin=http://localhost:5173")
@ActiveProfiles({"local", "test"})
@TestPropertySource("classpath:application-test.properties")
@DisplayName("[API] 회원 · 탈퇴·재가입")
class AccountWithdrawalIntegrationTest {

    private static final Duration TIMEOUT = Duration.ofSeconds(10);
    private static final String PASSWORD = "Test1234!";
    private static final String ME = "/api/user/me";

    @LocalServerPort int port;
    @Autowired UserRepository users;
    @Autowired DatabaseClient database;
    @Autowired SessionService sessions;
    @Autowired AccountWithdrawalService withdrawal;
    @Autowired JwtService jwt;
    @Autowired RefreshTokenStore refreshTokens;
    @Autowired PasswordEncoder passwordEncoder;
    @Autowired ReactiveTransactionManager transactionManager;
    @Autowired ObjectMapper mapper;

    private WebTestClient http;
    private Long userId;
    private Long projectId;
    private Long sessionId;
    private Long newUserId;
    private String email;
    private String access;
    private JwtService.RefreshToken refresh;

    @BeforeEach
    void setUp() {
        http = TestHttp.client(port, TIMEOUT);
        var user = users.save(User.builder().email(UUID.randomUUID() + "@example.invalid")
                .name("탈퇴 테스트").password(passwordEncoder.encode(PASSWORD)).build()).block(TIMEOUT);
        userId = user.getId();
        email = user.getEmail();
        access = jwt.createAccessToken(userId, 0);
        projectId = database.sql("INSERT INTO projects (user_id, title, status) VALUES (:id, '테스트', 'READY') RETURNING id")
                .bind("id", userId).mapValue(Long.class).one().block(TIMEOUT);
        // 기존 READY 세션을 준비해 인증 변경·탈퇴와 세션 시작의 경합을 검증한다.
        sessionId = SessionFixtures.readySession(database, projectId, userId).block(TIMEOUT);
    }

    @AfterEach
    void cleanUp() {
        if (refresh != null) refreshTokens.delete(refresh.tokenId(), userId).block(TIMEOUT);
        if (sessionId != null) SessionFixtures.removeReadySessionFixture(database, sessionId, projectId).block(TIMEOUT);
        if (projectId != null) database.sql("DELETE FROM projects WHERE id = :id").bind("id", projectId).then().block(TIMEOUT);
        if (newUserId != null) users.deleteById(newUserId).block(TIMEOUT);
        if (userId != null) users.deleteById(userId).block(TIMEOUT);
    }

    @Nested
    @DisplayName("POST /api/user/signup · 탈퇴 후 재가입")
    class Reregistration {

        @DisplayName("탈퇴 이메일로 재가입 → 새 회원 ID 발급·기존 소유권 미승계")
        @Test
        void reregistrationCreatesANewAccountWithoutInheritingOldOwnership() {
            Long extraAdminId = database.sql("""
                    INSERT INTO users (email, password, name, role)
                    VALUES (:email, 'hash', '보조관리자', 'ADMIN') RETURNING id
                    """).bind("email", "extra-admin-" + UUID.randomUUID() + "@ptsd.demo")
                    .mapValue(Long.class).one().block(TIMEOUT);
            try {
                database.sql("UPDATE users SET role = 'ADMIN' WHERE id = :id")
                        .bind("id", userId).then().block(TIMEOUT);
                withdraw(PASSWORD).expectStatus().isNoContent();

                String newPassword = "Different123!";
                var registered = signUp(newPassword).expectStatus().isCreated().expectBody().returnResult();
                newUserId = mapper.readTree(registered.getResponseBody()).path("data").path("userId").asLong();
                assertThat(newUserId).isNotEqualTo(userId);
                assertThat(users.findActiveRoleByIdAndAuthVersion(newUserId, 0).block(TIMEOUT)).isEqualTo("USER");
                assertThat(users.findById(userId).block(TIMEOUT).getDeletedAt()).isNotNull();
                assertThat(database.sql("SELECT user_id FROM projects WHERE id = :id")
                        .bind("id", projectId).mapValue(Long.class).one().block(TIMEOUT)).isEqualTo(userId);
                assertThat(database.sql("SELECT user_id FROM sessions WHERE id = :id")
                        .bind("id", sessionId).mapValue(Long.class).one().block(TIMEOUT)).isEqualTo(userId);

                login(PASSWORD).expectStatus().isUnauthorized();
                var loggedIn = login(newPassword).expectStatus().isOk().expectBody().returnResult();
                var tokens = mapper.readTree(loggedIn.getResponseBody()).path("data");
                String newAccess = tokens.path("accessToken").asString();
                var newRefresh = jwt.validateRefreshToken(loggedIn.getResponseCookies().getFirst("refreshToken").getValue());
                try {
                    assertThat(jwt.validateAccessToken(newAccess).userId()).isEqualTo(newUserId);
                    http.get().uri("/api/project/{id}", projectId).headers(headers -> headers.setBearerAuth(newAccess))
                            .exchange().expectStatus().isNotFound();
                    http.get().uri(ME).headers(headers -> headers.setBearerAuth(access))
                            .exchange().expectStatus().isUnauthorized();
                    signUp(newPassword).expectStatus().isEqualTo(HttpStatus.CONFLICT);
                } finally {
                    refreshTokens.delete(newRefresh.tokenId(), newUserId).block(TIMEOUT);
                }
            } finally {
                if (extraAdminId != null) users.deleteById(extraAdminId).block(TIMEOUT);
            }
        }

        @DisplayName("유일한 관리자 탈퇴 요청 → 409 반환")
        @Test
        void blocksWithdrawalOfLastRemainingAdmin() {
            database.sql("UPDATE users SET role = 'ADMIN' WHERE id = :id")
                    .bind("id", userId).then().block(TIMEOUT);
            withdraw(PASSWORD).expectStatus().isEqualTo(HttpStatus.CONFLICT);
        }

        @DisplayName("동일 이메일 동시 재가입 → 한 요청만 성공")
        @Test
        void concurrentReregistrationsCreateOnlyOneActiveAccount() throws Exception {
            withdraw(PASSWORD).expectStatus().isNoContent();

            var first = CompletableFuture.supplyAsync(() -> signUp(PASSWORD).returnResult(byte[].class).getStatus().value());
            var second = CompletableFuture.supplyAsync(() -> signUp(PASSWORD).returnResult(byte[].class).getStatus().value());
            CompletableFuture.allOf(first, second).get(TIMEOUT.toSeconds(), TimeUnit.SECONDS);
            newUserId = users.findByEmailAndDeletedAtIsNull(email).block(TIMEOUT).getId();
            assertThat(newUserId).isNotEqualTo(userId);
            assertThat(java.util.List.of(first.join(), second.join())).containsExactlyInAnyOrder(201, 409);
        }
    }

    @Nested
    @DisplayName("DELETE /api/user/me · 회원탈퇴")
    class Withdrawal {

        @DisplayName("탈퇴 완료 → 기존 토큰·접속 티켓 차단")
        @Test
        void withdrawsAccountAndBlocksExistingAccessRefreshAndWebSocketTicket() {
            refresh = jwt.createRefreshToken(userId, 0);
            refreshTokens.save(refresh.tokenId(), userId, refresh.expiresAt()).block(TIMEOUT);
            String ticket = sessions.issueTicket(sessionId, userId, 0).block(TIMEOUT).ticket();

            var response = withdraw(PASSWORD).expectStatus().isNoContent().expectBody().isEmpty();
            var cookie = response.getResponseCookies().getFirst("refreshToken");
            assertThat(cookie).isNotNull();
            assertThat(cookie.getMaxAge()).isEqualTo(Duration.ZERO);
            assertThat(cookie.getPath()).isEqualTo("/api/user");
            var deleted = users.findById(userId).block(TIMEOUT);
            assertThat(deleted.getDeletedAt()).isNotNull().isEqualTo(deleted.getUpdatedAt());
            assertThat(status()).isEqualTo("READY");

            http.get().uri(ME).headers(headers -> headers.setBearerAuth(access))
                    .exchange().expectStatus().isUnauthorized();
            withdraw(PASSWORD).expectStatus().isUnauthorized();
            csrfRequest(HttpMethod.POST, "/api/user/login").contentType(MediaType.APPLICATION_JSON)
                    .bodyValue(Map.of("email", deleted.getEmail(), "password", PASSWORD))
                    .exchange().expectStatus().isUnauthorized();
            csrfRequest(HttpMethod.POST, "/api/user/refresh").cookie("refreshToken", refresh.token())
                    .exchange().expectStatus().isUnauthorized();
            http.get().uri("/api/ws/sessions/{id}?ticket={ticket}", sessionId, ticket)
                    .header(HttpHeaders.UPGRADE, "websocket")
                    .header(HttpHeaders.ORIGIN, "http://localhost:5173")
                    .exchange().expectStatus().isUnauthorized();
            assertThatThrownBy(() -> sessions.create(projectId, userId, SessionMode.PRACTICE).block(TIMEOUT))
                    .isInstanceOfSatisfying(ResponseStatusException.class,
                            error -> assertThat(error.getStatusCode()).isEqualTo(HttpStatus.NOT_FOUND));
        }

        @DisplayName("인증·CSRF·현재 비밀번호 오류 → 탈퇴 거절")
        @Test
        void checksAccessCsrfAndCurrentPasswordBeforeDeleting() {
            csrfRequest(HttpMethod.DELETE, ME).contentType(MediaType.APPLICATION_JSON)
                    .bodyValue(Map.of("currentPassword", PASSWORD)).exchange().expectStatus().isUnauthorized();
            http.method(HttpMethod.DELETE).uri(ME).headers(headers -> headers.setBearerAuth(access))
                    .contentType(MediaType.APPLICATION_JSON).bodyValue(Map.of("currentPassword", PASSWORD))
                    .exchange().expectStatus().isForbidden();
            withdraw(" ").expectStatus().isBadRequest();
            withdraw("Wrong1234!").expectStatus().isUnauthorized();
            assertThat(users.findById(userId).block(TIMEOUT).getDeletedAt()).isNull();
        }

        @DisplayName("세션 진행 중 탈퇴 → 409, 종료 후 탈퇴 성공")
        @Test
        void returnsConflictWhileTheSessionIsInProgress() {
            assertThat(sessions.start(sessionId, userId, 0).block(TIMEOUT)).isNotNull();
            withdraw(PASSWORD).expectStatus().isEqualTo(HttpStatus.CONFLICT);
            assertThat(users.findById(userId).block(TIMEOUT).getDeletedAt()).isNull();
            assertThat(status()).isEqualTo("IN_PROGRESS");

            sessions.end(sessionId).block(TIMEOUT);
            withdraw(PASSWORD).expectStatus().isNoContent();
        }
    }

    @Nested
    @DisplayName("회원탈퇴 · 세션 시작 경합")
    class SessionRace {

        @DisplayName("세션 시작이 먼저 커밋 → 대기 중인 탈퇴 거절")
        @Test
        void sessionStartWinsAndTheWaitingWithdrawalSeesTheCommittedSession() throws Exception {
            var ready = Sinks.<Void>one();
            var release = Sinks.<Void>one();
            var start = holdBeforeCommit(sessions.start(sessionId, userId, 0), ready, release);
            CompletableFuture<HttpStatus> outcome;
            try {
                ready.asMono().block(TIMEOUT);
                outcome = withdrawal.withdraw(userId, PASSWORD).toFuture().handle((unused, error) ->
                        error instanceof ResponseStatusException response ? HttpStatus.valueOf(response.getStatusCode().value()) : null);
                awaitContendingUserLock();
            } finally {
                release.tryEmitEmpty();
            }
            assertThat(start.get(TIMEOUT.toSeconds(), TimeUnit.SECONDS)).isNotNull();
            assertThat(outcome.get(TIMEOUT.toSeconds(), TimeUnit.SECONDS)).isEqualTo(HttpStatus.CONFLICT);
            assertThat(status()).isEqualTo("IN_PROGRESS");
        }

        @DisplayName("세션 시작 롤백 → 대기 중인 탈퇴 성공")
        @Test
        void waitingWithdrawalSucceedsWhenSessionStartRollsBack() throws Exception {
            var ready = Sinks.<Void>one();
            var release = Sinks.<Void>one();
            var transaction = TransactionalOperator.create(transactionManager);
            var start = transaction.execute(tx -> sessions.start(sessionId, userId, 0).flatMap(started -> {
                tx.setRollbackOnly();
                ready.tryEmitEmpty();
                return release.asMono();
            })).then().toFuture();

            CompletableFuture<Void> deleting;
            try {
                ready.asMono().block(TIMEOUT);
                deleting = withdrawal.withdraw(userId, PASSWORD).toFuture();
                awaitContendingUserLock();
            } finally {
                release.tryEmitEmpty();
            }

            start.get(TIMEOUT.toSeconds(), TimeUnit.SECONDS);
            deleting.get(TIMEOUT.toSeconds(), TimeUnit.SECONDS);
            assertThat(status()).isEqualTo("READY");
            assertThat(users.findById(userId).block(TIMEOUT).getDeletedAt()).isNotNull();
        }

        @DisplayName("티켓 소비 후 탈퇴가 먼저 커밋 → 세션 시작 거절")
        @Test
        void withdrawalWinsEvenWhenTheWebSocketTicketWasAlreadyConsumed() throws Exception {
            String ticket = sessions.issueTicket(sessionId, userId, 0).block(TIMEOUT).ticket();
            assertThat(sessions.consumeTicket(sessionId, ticket).block(TIMEOUT))
                    .isEqualTo(new SessionService.TicketOwner(userId, 0));

            var ready = Sinks.<Void>one();
            var release = Sinks.<Void>one();
            var deleting = holdBeforeCommit(withdrawal.withdraw(userId, PASSWORD).thenReturn(true), ready, release);
            CompletableFuture<SessionStartData> start;
            try {
                ready.asMono().block(TIMEOUT);
                start = sessions.start(sessionId, userId, 0).toFuture();
                awaitContendingUserLock();
            } finally {
                release.tryEmitEmpty();
            }
            assertThat(deleting.get(TIMEOUT.toSeconds(), TimeUnit.SECONDS)).isTrue();
            assertThat(start.get(TIMEOUT.toSeconds(), TimeUnit.SECONDS)).isNull();
            assertThat(status()).isEqualTo("READY");
        }
    }

    private <T> CompletableFuture<T> holdBeforeCommit(Mono<T> operation, Sinks.One<Void> ready, Sinks.One<Void> release) {
        var transaction = TransactionalOperator.create(transactionManager);
        return transaction.transactional(operation.flatMap(value -> {
            ready.tryEmitEmpty();
            return release.asMono().thenReturn(value);
        })).toFuture();
    }

    private void awaitContendingUserLock() {
        // 다음 요청이 실제 DB 행 잠금에 대기하는 것을 확인한 뒤 먼저 시작한 트랜잭션을 풀어준다.
        var waiting = database.sql("""
                SELECT EXISTS (SELECT 1 FROM pg_stat_activity
                    WHERE datname = current_database() AND wait_event_type = 'Lock'
                      AND query LIKE 'SELECT id FROM users%FOR UPDATE%')
                """).mapValue(Boolean.class).one();
        assertThat(waiting.filter(Boolean.TRUE::equals)
                .repeatWhenEmpty(repeats -> repeats.delayElements(Duration.ofMillis(20)))
                .block(TIMEOUT)).isTrue();
    }

    private String status() {
        return database.sql("SELECT status::text FROM sessions WHERE id = :id")
                .bind("id", sessionId).mapValue(String.class).one().block(TIMEOUT);
    }

    private WebTestClient.ResponseSpec withdraw(String password) {
        return csrfRequest(HttpMethod.DELETE, ME).headers(headers -> headers.setBearerAuth(access))
                .contentType(MediaType.APPLICATION_JSON).bodyValue(Map.of("currentPassword", password)).exchange();
    }

    private WebTestClient.ResponseSpec signUp(String password) {
        return csrfRequest(HttpMethod.POST, "/api/user/signup").contentType(MediaType.APPLICATION_JSON)
                .bodyValue(Map.of("email", email, "password", password, "name", "재가입 테스트")).exchange();
    }

    private WebTestClient.ResponseSpec login(String password) {
        return csrfRequest(HttpMethod.POST, "/api/user/login").contentType(MediaType.APPLICATION_JSON)
                .bodyValue(Map.of("email", email, "password", password)).exchange();
    }

    private WebTestClient.RequestBodySpec csrfRequest(HttpMethod method, String path) {
        var csrf = http.get().uri("/api/user/csrf").exchange().expectStatus().isOk().expectBody().returnResult();
        var data = mapper.readTree(csrf.getResponseBody()).path("data");
        return http.method(method).uri(path)
                .cookie("XSRF-TOKEN", csrf.getResponseCookies().getFirst("XSRF-TOKEN").getValue())
                .header(data.path("headerName").asString(), data.path("token").asString());
    }
}
