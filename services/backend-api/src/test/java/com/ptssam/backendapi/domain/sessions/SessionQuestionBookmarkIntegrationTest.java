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
import org.springframework.http.HttpMethod;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.TestPropertySource;
import org.springframework.test.web.reactive.server.WebTestClient;
import org.springframework.web.reactive.function.client.WebClient;
import reactor.core.publisher.Mono;
import tools.jackson.databind.ObjectMapper;

import java.time.Duration;
import java.util.List;
import java.util.Map;

import static org.assertj.core.api.Assertions.assertThat;

@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT,
        properties = "spring.sql.init.data-locations=classpath:db/local/session-seed.sql")
@ActiveProfiles({"local", "test"})
@TestPropertySource("classpath:application-test.properties")
@DisplayName("[세션] 질문 북마크 등록·조회·해제")
class SessionQuestionBookmarkIntegrationTest {
    private static final Duration TIMEOUT = Duration.ofSeconds(10);
    private static final String BOOKMARK = "/api/sessions/{sessionId}/bookmarks/{questionRef}";
    private static final String LIST = "/api/project/{projectId}/bookmarks";
    private static final String REPORT = "/api/sessions/{sessionId}/report";
    private static final String REF = "bb887e73-4dce-4aef-90ef-423b2873a091";

    @Autowired DatabaseClient database;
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
    @DisplayName("같은 질문도 회차별로 저장하고 동시 등록은 한 건만 남긴다")
    void savesTheSameQuestionSeparatelyBySession() {
        long first = report(List.of(answered("1회차 답변", "1회차 피드백")), "EVALUATED");
        long second = report(List.of(answered("2회차 답변", "2회차 피드백")), "EVALUATED");
        Csrf csrf = csrf();
        var pair = Mono.zip(save(first, csrf), save(first, csrf)).block(TIMEOUT);
        assertThat(pair).isNotNull();
        assertThat(List.of(pair.getT1(), pair.getT2())).containsExactly(204, 204);
        change(HttpMethod.PUT, second, REF, ownerToken).expectStatus().isNoContent();

        String laterToken = jwt.createAccessToken(userId("session01@example.invalid"), 0);
        http.get().uri(LIST, projectId).headers(h -> h.setBearerAuth(laterToken)).exchange()
                .expectStatus().isOk().expectBody().jsonPath("$.data.length()").isEqualTo(2)
                .jsonPath("$.data[0].sessionId").isEqualTo(Long.toString(second))
                .jsonPath("$.data[0].questionRef").isEqualTo(REF)
                .jsonPath("$.data[0].question").isEqualTo("같은 본 질문")
                .jsonPath("$.data[1].sessionId").isEqualTo(Long.toString(first));
        http.get().uri(LIST + "?sessionId={sessionId}", projectId, first)
                .headers(h -> h.setBearerAuth(ownerToken)).exchange()
                .expectStatus().isOk().expectBody().jsonPath("$.data.length()").isEqualTo(1)
                .jsonPath("$.data[0].sessionId").isEqualTo(Long.toString(first));

        getReport(first).expectStatus().isOk().expectBody()
                .jsonPath("$.data.bookmarkedQuestionRefs[0]").isEqualTo(REF)
                .jsonPath("$.data.report.questions[0].turns[0].transcript").isEqualTo("1회차 답변")
                .jsonPath("$.data.report.questions[0].feedback").isEqualTo("1회차 피드백");
        getReport(second).expectStatus().isOk().expectBody()
                .jsonPath("$.data.report.questions[0].turns[0].transcript").isEqualTo("2회차 답변")
                .jsonPath("$.data.report.questions[0].turns[1].kind").isEqualTo("FOLLOWUP")
                .jsonPath("$.data.report.questions[0].turns[1].transcript").isEqualTo("꼬리 답변");

        change(HttpMethod.DELETE, first, REF, ownerToken).expectStatus().isNoContent();
        change(HttpMethod.DELETE, first, REF, ownerToken).expectStatus().isNoContent();
        getReport(first).expectStatus().isOk().expectBody()
                .jsonPath("$.data.bookmarkedQuestionRefs.length()").isEqualTo(0);
        getReport(second).expectStatus().isOk().expectBody()
                .jsonPath("$.data.bookmarkedQuestionRefs[0]").isEqualTo(REF);
    }

    @Test
    @DisplayName("공백 답변·꼬리질문에만 답한 기록·없는 질문을 등록하지 않는다")
    void rejectsQuestionsWithoutAnAnsweredMainTurn() {
        long session = report(List.of(
                answered("  \t\n", "피드백"),
                Map.of("questionRef", "no-main", "turns", List.of(turn("FOLLOWUP", "꼬리질문", "꼬리 답변"))),
                Map.of("questionRef", "broken-turns", "turns", turn("MAIN", "본 질문", "답변"))
        ), "EVALUATED");
        for (String ref : List.of(REF, "no-main", "broken-turns", "missing")) {
            change(HttpMethod.PUT, session, ref, ownerToken).expectStatus().isBadRequest();
        }
        http.get().uri(LIST, projectId).headers(h -> h.setBearerAuth(ownerToken)).exchange()
                .expectStatus().isOk().expectBody().jsonPath("$.data.length()").isEqualTo(0);
    }

    @Test
    @DisplayName("기존 보고서에서 참조값이 중복된 질문은 거절하고 고유한 질문은 등록한다")
    void rejectsAmbiguousQuestionReferencesInExistingReports() {
        long session = report(List.of(
                answered("첫 번째 답변", "피드백"),
                answered("  ", "두 번째 질문"),
                Map.of("questionRef", "unique", "turns", List.of(turn("MAIN", "고유한 질문", "정상 답변")))
        ), "EVALUATED");
        change(HttpMethod.PUT, session, REF, ownerToken).expectStatus().isEqualTo(409);
        change(HttpMethod.PUT, session, "unique", ownerToken).expectStatus().isNoContent();

        http.get().uri(LIST, projectId).headers(h -> h.setBearerAuth(ownerToken)).exchange()
                .expectStatus().isOk().expectBody().jsonPath("$.data.length()").isEqualTo(1)
                .jsonPath("$.data[0].questionRef").isEqualTo("unique");
    }

    @Test
    @DisplayName("타인·삭제 프로젝트와 평가 미완료 회차를 숨기고 인증 및 CSRF를 검증한다")
    void scopesBookmarksToTheActiveOwnerAndCompletedReport() {
        long session = report(List.of(answered("내 답변", "피드백")), "EVALUATED");
        long pending = report(List.of(answered("내 답변", "피드백")), "EVALUATING");
        change(HttpMethod.PUT, session, REF, otherToken).expectStatus().isNotFound();
        change(HttpMethod.DELETE, session, REF, otherToken).expectStatus().isNotFound();
        change(HttpMethod.PUT, pending, REF, ownerToken).expectStatus().isNotFound();
        http.get().uri(LIST, projectId).headers(h -> h.setBearerAuth(otherToken)).exchange().expectStatus().isNotFound();
        http.get().uri(LIST, projectId).exchange().expectStatus().isUnauthorized();
        http.put().uri(BOOKMARK, session, REF).headers(h -> h.setBearerAuth(ownerToken)).exchange()
                .expectStatus().isForbidden();

        change(HttpMethod.PUT, session, REF, ownerToken).expectStatus().isNoContent();
        database.sql("UPDATE projects SET deleted_at = now() WHERE id = :id").bind("id", projectId)
                .fetch().rowsUpdated().block(TIMEOUT);
        http.get().uri(LIST, projectId).headers(h -> h.setBearerAuth(ownerToken)).exchange().expectStatus().isNotFound();
        change(HttpMethod.DELETE, session, REF, ownerToken).expectStatus().isNotFound();
    }

    private WebTestClient.ResponseSpec change(HttpMethod method, long session, String ref, String token) {
        Csrf csrf = csrf();
        return http.method(method).uri(BOOKMARK, session, ref).headers(h -> h.setBearerAuth(token))
                .cookie("XSRF-TOKEN", csrf.cookie()).header(csrf.headerName(), csrf.token()).exchange();
    }

    private Mono<Integer> save(long sessionId, Csrf csrf) {
        return WebClient.create(TestHttp.baseUrl(port)).put().uri(BOOKMARK, sessionId, REF)
                .headers(h -> h.setBearerAuth(ownerToken))
                .cookie("XSRF-TOKEN", csrf.cookie()).header(csrf.headerName(), csrf.token())
                .exchangeToMono(response -> response.releaseBody().thenReturn(response.statusCode().value()));
    }

    private WebTestClient.ResponseSpec getReport(long sessionId) {
        return http.get().uri(REPORT, sessionId).headers(h -> h.setBearerAuth(ownerToken)).exchange();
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

    private static Map<String, Object> answered(String transcript, String feedback) {
        return Map.of("questionRef", REF, "feedback", feedback,
                "turns", List.of(turn("MAIN", "같은 본 질문", transcript), turn("FOLLOWUP", "꼬리질문", "꼬리 답변")));
    }

    private static Map<String, String> turn(String kind, String question, String transcript) {
        return Map.of("turnId", kind, "kind", kind, "question", question, "transcript", transcript);
    }

    private record Csrf(String cookie, String headerName, String token) {}
}
