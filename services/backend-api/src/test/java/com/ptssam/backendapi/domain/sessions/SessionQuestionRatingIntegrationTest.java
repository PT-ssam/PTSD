package com.ptssam.backendapi.domain.sessions;

import com.ptssam.backendapi.global.security.JwtService;
import com.ptssam.backendapi.support.TestHttp;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.TestInfo;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.transaction.ReactiveTransactionManager;
import org.springframework.transaction.reactive.TransactionalOperator;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.TestPropertySource;
import org.springframework.test.web.reactive.server.WebTestClient;
import org.springframework.web.reactive.function.client.WebClient;
import reactor.core.publisher.Mono;
import reactor.core.publisher.Sinks;
import tools.jackson.databind.ObjectMapper;

import java.time.Duration;
import java.time.OffsetDateTime;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.TimeUnit;

import static org.assertj.core.api.Assertions.assertThat;

@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT,
        properties = "spring.sql.init.data-locations=classpath:db/local/session-seed.sql")
@ActiveProfiles({"local", "test"})
@TestPropertySource("classpath:application-test.properties")
@DisplayName("[세션] 질문 평가 저장·조회·취소")
class SessionQuestionRatingIntegrationTest {
    private static final Duration TIMEOUT = Duration.ofSeconds(10);
    private static final String RATING = "/api/sessions/{sessionId}/question-ratings/{questionRef}";
    private static final String LIST = "/api/sessions/{sessionId}/question-ratings";
    private static final String REF = "bb887e73-4dce-4aef-90ef-423b2873a091";

    @Autowired DatabaseClient database;
    @Autowired ReactiveTransactionManager transactions;
    @Autowired JwtService jwt;
    @Autowired ObjectMapper mapper;
    @LocalServerPort int port;

    private WebTestClient http;
    private String ownerToken;
    private String otherToken;
    private long projectId;

    @BeforeEach
    void setUp(TestInfo test) {
        http = TestHttp.client(port, TIMEOUT);
        long owner = userId("session01@example.invalid");
        ownerToken = jwt.createAccessToken(owner, 0);
        otherToken = jwt.createAccessToken(userId("session02@example.invalid"), 0);
        projectId = database.sql("""
                INSERT INTO projects (user_id, title, status) VALUES (:owner, :title, 'READY') RETURNING id
                """).bind("owner", owner).bind("title", test.getTestMethod().orElseThrow().getName()).mapValue(Long.class).one().block(TIMEOUT);
    }

    @Test
    @DisplayName("평가 목록 조회에서 세션 ID가 0이면 400을 반환한다")
    void rejectsInvalidGetPath() {
        list(0, ownerToken).expectStatus().isBadRequest();
    }

    @Test
    @DisplayName("평가 저장에서 공백 질문 참조와 음수 세션 ID를 각각 거절한다")
    void rejectsInvalidPutPath() {
        var body = Map.of("rating", "LIKE");
        put(1, " ", ownerToken, body).expectStatus().isBadRequest();
        put(-1, REF, ownerToken, body).expectStatus().isBadRequest();
    }

    @Test
    @DisplayName("평가 취소에서 공백 질문 참조와 음수 세션 ID를 각각 거절한다")
    void rejectsInvalidDeletePath() {
        delete(1, " ").expectStatus().isBadRequest();
        delete(-1, REF).expectStatus().isBadRequest();
    }

    @Test
    @DisplayName("동일한 평가 재전송은 수정 시각을 유지하고 평가 변경은 기존 이유를 지운다")
    void preservesTimestampOnReplay() {
        long id = report(List.of(Map.of("questionRef", REF)), "EVALUATED");
        var body = Map.of("rating", "DISLIKE", "reason", "자료에\n이미 있어요");
        list(id, ownerToken).expectStatus().isOk().expectBody().jsonPath("$.data.length()").isEqualTo(0);
        put(id, REF, ownerToken, body).expectStatus().isOk();
        var before = updated(id);
        put(id, REF, ownerToken, body).expectStatus().isOk();
        assertThat(updated(id)).isEqualTo(before);
        list(id, ownerToken).expectStatus().isOk().expectBody().jsonPath("$.data[0].reason").isEqualTo(body.get("reason"));
        put(id, REF, ownerToken, Map.of("rating", "LIKE")).expectStatus().isOk();
        assertThat(updated(id)).isAfter(before);
        assertThat(database.sql("""
                SELECT reason IS NULL FROM session_question_ratings WHERE session_id = :id AND question_ref = :ref
                """).bind("id", id).bind("ref", REF).mapValue(Boolean.class).one().block(TIMEOUT)).isTrue();
        list(id, ownerToken).expectStatus().isOk().expectBody().jsonPath("$.data[0].rating").isEqualTo("LIKE")
                .jsonPath("$.data[0].reason").isEmpty();
        delete(id, REF).expectStatus().isNoContent();
        delete(id, REF).expectStatus().isNoContent();
        list(id, ownerToken).expectStatus().isOk().expectBody().jsonPath("$.data.length()").isEqualTo(0);
    }

    @Test
    @DisplayName("같은 질문의 첫 PUT 두 건이 동시에 들어와도 둘 다 성공하고 한 행만 저장한다")
    void concurrentFirstWrites() throws Exception {
        long id = report(List.of(Map.of("questionRef", REF)), "EVALUATED");
        var csrf = csrf();
        var locked = Sinks.<Integer>one();
        var release = Sinks.<Void>empty();
        // 부모 보고서의 FK 검사를 지연시켜 첫 PUT의 신규 평가 행을 미커밋 상태로 유지한다.
        var holder = TransactionalOperator.create(transactions).transactional(
                database.sql("SELECT pg_backend_pid() FROM session_reports WHERE session_id = :id FOR UPDATE")
                        .bind("id", id).mapValue(Integer.class).one()
                        .doOnNext(locked::tryEmitValue).then(release.asMono())
                        .doOnError(locked::tryEmitError)).toFuture();
        CompletableFuture<Integer> first = null;
        CompletableFuture<Integer> second = null;
        try {
            int holderPid = locked.asMono().block(TIMEOUT);
            first = asyncPut(id, csrf, "LIKE").toFuture();
            int firstPid = waitForBlockedWriter(holderPid);
            second = asyncPut(id, csrf, "DISLIKE").toFuture();
            // 두 번째 PUT이 첫 번째 PUT의 트랜잭션 종료를 기다리는 순간을 DB에서 확인한다.
            assertThat(waitForBlockedWriter(firstPid)).isNotEqualTo(firstPid);
        } finally {
            release.tryEmitEmpty();
            holder.get(TIMEOUT.toSeconds(), TimeUnit.SECONDS);
            if (first != null) assertThat(first.get(TIMEOUT.toSeconds(), TimeUnit.SECONDS)).isEqualTo(200);
            if (second != null) assertThat(second.get(TIMEOUT.toSeconds(), TimeUnit.SECONDS)).isEqualTo(200);
        }
        var rows = database.sql("SELECT rating FROM session_question_ratings WHERE session_id=:id AND question_ref=:ref")
                .bind("id", id).bind("ref", REF).mapValue(String.class).all().collectList().block(TIMEOUT);
        assertThat(rows).containsExactly("DISLIKE");
    }

    @Test
    @DisplayName("이유에 NUL이 있거나 평가 값이 잘못되면 400을 반환하고 기존 평가를 보존한다")
    void invalidInputPreservesRating() {
        long id = report(List.of(Map.of("questionRef", REF)), "EVALUATED");
        put(id, REF, ownerToken, Map.of("rating", "LIKE")).expectStatus().isOk();
        var before = updated(id);
        put(id, REF, ownerToken, Map.of("rating", "DISLIKE", "reason", "앞\0뒤")).expectStatus().isBadRequest();
        put(id, REF, ownerToken, Map.of("rating", "OTHER")).expectStatus().isBadRequest();
        assertThat(updated(id)).isEqualTo(before);
        list(id, ownerToken).expectStatus().isOk().expectBody().jsonPath("$.data[0].rating").isEqualTo("LIKE");
    }

    @Test
    @DisplayName("타인 회차·없는 질문은 404, 중복된 질문 참조는 409를 반환한다")
    void restrictsTargets() {
        long id = report(List.of(Map.of("questionRef", REF), Map.of("questionRef", REF)), "EVALUATED");
        var body = Map.of("rating", "LIKE");
        list(id, otherToken).expectStatus().isNotFound();
        put(id, REF, otherToken, body).expectStatus().isNotFound();
        put(id, "missing", ownerToken, body).expectStatus().isNotFound();
        put(id, REF, ownerToken, body).expectStatus().isEqualTo(409);
        delete(id, REF).expectStatus().isEqualTo(409);
    }

    private int waitForBlockedWriter(int blockerPid) {
        return database.sql("""
                SELECT pid FROM pg_stat_activity
                WHERE datname = current_database() AND wait_event_type = 'Lock'
                  AND :pid = ANY(pg_blocking_pids(pid))
                """).bind("pid", blockerPid).mapValue(Integer.class).one()
                .repeatWhenEmpty(retries -> retries.delayElements(Duration.ofMillis(20))).block(TIMEOUT);
    }

    private OffsetDateTime updated(long id) {
        return database.sql("SELECT updated_at FROM session_question_ratings WHERE session_id=:id AND question_ref=:ref")
                .bind("id", id).bind("ref", REF).mapValue(OffsetDateTime.class).one().block(TIMEOUT);
    }

    private WebTestClient.ResponseSpec list(long id, String token) {
        return http.get().uri(LIST, id).headers(h -> h.setBearerAuth(token)).exchange();
    }

    private WebTestClient.ResponseSpec put(long id, String ref, String token, Map<String, String> body) {
        var csrf = csrf();
        return http.put().uri(RATING, id, ref).headers(h -> h.setBearerAuth(token))
                .cookie("XSRF-TOKEN", csrf.cookie()).header(csrf.headerName(), csrf.token()).bodyValue(body).exchange();
    }

    private WebTestClient.ResponseSpec delete(long id, String ref) {
        var csrf = csrf();
        return http.delete().uri(RATING, id, ref).headers(h -> h.setBearerAuth(ownerToken))
                .cookie("XSRF-TOKEN", csrf.cookie()).header(csrf.headerName(), csrf.token()).exchange();
    }

    private Mono<Integer> asyncPut(long id, Csrf csrf, String rating) {
        return WebClient.create(TestHttp.baseUrl(port)).put().uri(RATING, id, REF)
                .headers(h -> h.setBearerAuth(ownerToken))
                .cookie("XSRF-TOKEN", csrf.cookie()).header(csrf.headerName(), csrf.token())
                .bodyValue(Map.of("rating", rating))
                .exchangeToMono(response -> response.releaseBody().thenReturn(response.statusCode().value()));
    }

    private Csrf csrf() {
        var response = http.get().uri("/api/user/csrf").exchange().expectStatus().isOk().expectBody().returnResult();
        var data = mapper.readTree(response.getResponseBody()).path("data");
        return new Csrf(response.getResponseCookies().getFirst("XSRF-TOKEN").getValue(),
                data.path("headerName").asString(), data.path("token").asString());
    }

    private long userId(String email) {
        return database.sql("SELECT id FROM users WHERE email = :email").bind("email", email)
                .mapValue(Long.class).one().block(TIMEOUT);
    }

    private long report(List<?> questions, String status) {
        return database.sql("""
                WITH new_session AS (
                    INSERT INTO sessions (project_id, user_id, status, started_at, ended_at)
                    SELECT id, user_id, CAST(:status AS session_status), now(), now()
                    FROM projects WHERE id = :project RETURNING id
                ), new_job AS (
                    INSERT INTO evaluation_jobs (session_id, status, completed_at)
                    SELECT id, 'SUCCEEDED', now() FROM new_session RETURNING session_id
                )
                INSERT INTO session_reports (session_id, report_version, report)
                SELECT session_id, 'ptssam.report/v1',
                       jsonb_build_object('sessionId', session_id::text, 'questions', CAST(:questions AS jsonb))
                FROM new_job RETURNING session_id
                """).bind("project", projectId).bind("status", status)
                .bind("questions", mapper.writeValueAsString(questions))
                .mapValue(Long.class).one().block(TIMEOUT);
    }

    private record Csrf(String cookie, String headerName, String token) {}
}
