package com.ptssam.backendapi.domain.sessions;

import com.ptssam.backendapi.domain.fielddata.repository.FieldDataRepository;
import com.ptssam.backendapi.domain.sessions.service.SessionService;
import com.ptssam.backendapi.global.security.JwtService;
import com.ptssam.backendapi.support.TestHttp;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.http.HttpStatus;
import org.springframework.http.HttpStatusCode;
import org.springframework.http.MediaType;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.TestPropertySource;
import org.springframework.test.web.reactive.server.WebTestClient;
import org.springframework.transaction.ReactiveTransactionManager;
import org.springframework.transaction.reactive.TransactionalOperator;
import reactor.core.publisher.Mono;
import reactor.core.publisher.Sinks;
import tools.jackson.databind.ObjectMapper;

import java.time.Duration;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.TimeUnit;

import static org.assertj.core.api.Assertions.assertThat;

@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT, properties = {
        "spring.sql.init.data-locations=classpath:db/local/session-seed.sql,classpath:fixtures/session-personas.sql",
        "app.document-jobs.callback-token=session-field-data-service-token-for-test"
})
@ActiveProfiles({"local", "test"})
@TestPropertySource("classpath:application-test.properties")
@DisplayName("[API] 세션 · 심사위원별 현장데이터 선택")
class SessionFieldDataIntegrationTest {
    private static final Duration TIMEOUT = Duration.ofSeconds(10);
    private static final String SERVICE_TOKEN = "session-field-data-service-token-for-test";
    private static final long PROJECT = 1;

    @Autowired DatabaseClient database;
    @Autowired JwtService jwtService;
    @Autowired ObjectMapper mapper;
    @Autowired SessionService sessions;
    @Autowired FieldDataRepository fieldData;
    @Autowired ReactiveTransactionManager transactionManager;
    @LocalServerPort int port;

    private WebTestClient client;
    private String accessToken;
    private long owner;
    private long technologyPersona;
    private long financePersona;

    @BeforeEach
    void prepare() {
        client = TestHttp.client(port, TIMEOUT);
        owner = id("SELECT user_id FROM projects WHERE id = 1");
        accessToken = jwtService.createAccessToken(owner, 0);
        technologyPersona = id("SELECT persona_id FROM personas WHERE name = '위원-1-TECHNOLOGY'");
        financePersona = id("SELECT persona_id FROM personas WHERE name = '위원-1-FINANCE'");
    }

    @Test
    @DisplayName("선택한 회차의 기술위원에게 같은 분야의 Q&A만 제공한다")
    void returnsOnlySelectedFieldForThisSession() {
        long data = data(owner);
        addQuestion(data, "TECHNOLOGY", "기술 검증 질문");
        addQuestion(data, "FINANCE", "재무 검증 질문");
        long session = createSession(request(List.of(technologyPersona, financePersona),
                List.of(selection(technologyPersona, data))));
        read(session, SERVICE_TOKEN).expectStatus().isNotFound();
        assertThat(linkCount(session)).isEqualTo(1);

        assertThat(sessions.start(session, owner, 0).block(TIMEOUT)).isNotNull();
        read(session, SERVICE_TOKEN).expectStatus().isOk()
                .expectHeader().valueEquals("Cache-Control", "no-store")
                .expectBody()
                .jsonPath("$.data.length()").isEqualTo(1)
                .jsonPath("$.data[0].personaId").isEqualTo(Long.toString(technologyPersona))
                .jsonPath("$.data[0].fieldDataId").isEqualTo(Long.toString(data))
                .jsonPath("$.data[0].items.length()").isEqualTo(1)
                .jsonPath("$.data[0].items[0].fieldCode").isEqualTo("TECHNOLOGY")
                .jsonPath("$.data[0].items[0].question").isEqualTo("기술 검증 질문")
                .jsonPath("$.data[0].items[0].answer").isEqualTo("현장 답변");
        read(session, accessToken).expectStatus().isUnauthorized();
        read(session, null).expectStatus().isUnauthorized();
        assertThat(sessions.pause(session, owner, 1, "{}").block(TIMEOUT)).isTrue();
        read(session, SERVICE_TOKEN).expectStatus().isOk().expectBody().jsonPath("$.data.length()").isEqualTo(1);
        database.sql("UPDATE sessions SET status='ENDED' WHERE id=:id").bind("id", session).then().block(TIMEOUT);
        read(session, SERVICE_TOKEN).expectStatus().isNotFound();

        long next = createSession(Map.of("projectId", PROJECT, "sourceSessionId", Long.toString(session)));
        assertThat(sessions.start(next, owner, 0).block(TIMEOUT)).isNotNull();
        read(next, SERVICE_TOKEN).expectStatus().isOk().expectBody().jsonPath("$.data.length()").isEqualTo(0);
        sessions.end(next).block(TIMEOUT);
    }

    @Test
    @DisplayName("선택 생략·빈 목록·목록이나 자료 ID가 null인 요청은 연결 없이 회차를 생성한다")
    void createsWithNoSelection() {
        var explicitNone = mapper.createObjectNode().put("personaId", Long.toString(technologyPersona))
                .putNull("fieldDataId");
        var nullSelections = mapper.createObjectNode().put("projectId", PROJECT).putNull("fieldDataSelections");
        for (var body : List.of(Map.of("projectId", PROJECT), request(List.of(technologyPersona), List.of()),
                request(List.of(technologyPersona), List.of(explicitNone)), nullSelections)) {
            long session = createSession(body);
            assertThat(linkCount(session)).isZero();
        }
    }

    @Test
    @DisplayName("두 위원이 서로 다른 자료를 선택하면 각 위원과 자료·질문이 정확히 연결된다")
    void mapsDifferentDataToEachPersona() {
        long technologyData = data(owner);
        addQuestion(technologyData, "TECHNOLOGY", "기술 자료의 기술 질문");
        addQuestion(technologyData, "FINANCE", "기술 자료의 재무 질문");
        long financeData = data(owner);
        addQuestion(financeData, "TECHNOLOGY", "재무 자료의 기술 질문");
        addQuestion(financeData, "FINANCE", "재무 자료의 재무 질문");

        long session = createSession(request(List.of(technologyPersona, financePersona),
                List.of(selection(financePersona, financeData), selection(technologyPersona, technologyData))));
        assertThat(linkCount(session)).isEqualTo(2);
        assertThat(sessions.start(session, owner, 0).block(TIMEOUT)).isNotNull();
        var result = read(session, SERVICE_TOKEN).expectStatus().isOk().expectBody().returnResult();
        sessions.end(session).block(TIMEOUT);

        assertThat(mapper.readTree(result.getResponseBody()).path("data").values()).satisfiesExactlyInAnyOrder(
                technology -> {
                    assertThat(technology.path("personaId").asString()).isEqualTo(Long.toString(technologyPersona));
                    assertThat(technology.path("fieldDataId").asString()).isEqualTo(Long.toString(technologyData));
                    assertThat(technology.path("items").values()).singleElement().satisfies(item ->
                            assertThat(item.path("question").asString()).isEqualTo("기술 자료의 기술 질문"));
                },
                finance -> {
                    assertThat(finance.path("personaId").asString()).isEqualTo(Long.toString(financePersona));
                    assertThat(finance.path("fieldDataId").asString()).isEqualTo(Long.toString(financeData));
                    assertThat(finance.path("items").values()).singleElement().satisfies(item ->
                            assertThat(item.path("question").asString()).isEqualTo("재무 자료의 재무 질문"));
                }
        );
    }

    @Test
    @DisplayName("선택한 자료를 삭제하면 연결이 남아 있어도 이후 조회에서 제외한다")
    void hidesDataDeletedAfterCreation() {
        long data = data(owner);
        addQuestion(data, "TECHNOLOGY", "삭제 대상 질문");
        long session = createSession(request(List.of(technologyPersona), List.of(selection(technologyPersona, data))));
        database.sql("UPDATE field_data SET deleted_at = now() WHERE id = :id")
                .bind("id", data).then().block(TIMEOUT);

        assertThat(sessions.start(session, owner, 0).block(TIMEOUT)).isNotNull();
        assertThat(linkCount(session)).isEqualTo(1);
        read(session, SERVICE_TOKEN).expectStatus().isOk().expectBody().jsonPath("$.data.length()").isEqualTo(0);
        sessions.end(session).block(TIMEOUT);
    }

    @Test
    @DisplayName("자료 삭제가 먼저 잠그면 회차 생성은 기다렸다가 400을 반환하고 모든 저장을 되돌린다")
    void waitsForDeletionThenRollsBackCreation() throws Exception {
        long data = data(owner);
        addQuestion(data, "TECHNOLOGY", "경합 자료의 질문");
        var before = rowCounts();
        var deleted = Sinks.<Integer>one();
        var allowCommit = Sinks.<Void>empty();
        var deletion = TransactionalOperator.create(transactionManager).transactional(
                database.sql("SELECT pg_backend_pid()").mapValue(Integer.class).one()
                        .flatMap(pid -> fieldData.delete(owner, data)
                                .doOnNext(updated -> {
                                    assertThat(updated).isTrue();
                                    deleted.tryEmitValue(pid);
                                })
                                .then(allowCommit.asMono()))
                        .doOnError(deleted::tryEmitError)).toFuture();

        CompletableFuture<HttpStatusCode> response = null;
        boolean waitedForDeletion;
        try {
            int blocker = deleted.asMono().block(TIMEOUT);
            var body = request(List.of(technologyPersona), List.of(selection(technologyPersona, data)));
            response = CompletableFuture.supplyAsync(() -> create(body).expectBody().returnResult().getStatus());
            // HTTP 응답보다 먼저 PostgreSQL에서 자료 삭제 트랜잭션을 기다리는지 확인한다.
            var waitingForDeletion = database.sql("""
                    SELECT EXISTS (
                        SELECT 1 FROM pg_stat_activity
                        WHERE datname = current_database() AND wait_event_type = 'Lock'
                          AND :pid = ANY(pg_blocking_pids(pid))
                    )
                    """).bind("pid", blocker).mapValue(Boolean.class).one()
                    .filter(Boolean.TRUE::equals).repeatWhenEmpty(retries -> retries.delayElements(Duration.ofMillis(20)));
            waitedForDeletion = Boolean.TRUE.equals(Mono.firstWithSignal(
                    waitingForDeletion, Mono.fromFuture(response, true).thenReturn(false)).block(TIMEOUT));
        } finally {
            allowCommit.tryEmitEmpty();
            var pending = response == null ? deletion : CompletableFuture.allOf(deletion, response);
            pending.get(TIMEOUT.toSeconds(), TimeUnit.SECONDS);
        }

        assertThat(waitedForDeletion).as("자료 삭제 커밋 대기").isTrue();
        assertThat(response.join()).isEqualTo(HttpStatus.BAD_REQUEST);
        assertThat(rowCounts()).isEqualTo(before);
    }

    @Test
    @DisplayName("타인 자료·분야 불일치·중복 위원·비참여 위원은 400으로 거절하고 회차 저장을 되돌린다")
    void rejectsInvalidSelectionsAndRollsBack() {
        long ownData = data(owner);
        addQuestion(ownData, "TECHNOLOGY", "정상 선택");
        long foreignData = data(id("SELECT user_id FROM projects WHERE id = 2"));
        addQuestion(foreignData, "FINANCE", "다른 회원 자료");
        var before = rowCounts();

        var tech = selection(technologyPersona, ownData);
        var both = List.of(technologyPersona, financePersona);
        create(request(both, List.of(tech, selection(financePersona, foreignData)))).expectStatus().isBadRequest();
        create(request(both, List.of(selection(financePersona, ownData)))).expectStatus().isBadRequest();
        create(request(both, List.of(tech, tech))).expectStatus().isBadRequest();
        create(request(List.of(financePersona), List.of(tech))).expectStatus().isBadRequest();

        database.sql("UPDATE field_data SET deleted_at = now() WHERE id = :id")
                .bind("id", ownData).then().block(TIMEOUT);
        create(request(both, List.of(tech))).expectStatus().isBadRequest();
        assertThat(rowCounts()).isEqualTo(before);
    }

    private static Map<String, Object> request(List<Long> participants, List<?> selections) {
        return Map.of("projectId", PROJECT, "participantPersonaIds", participants, "fieldDataSelections", selections);
    }

    private static Map<String, String> selection(long persona, long data) {
        return Map.of("personaId", Long.toString(persona), "fieldDataId", Long.toString(data));
    }

    private WebTestClient.ResponseSpec read(long session, String token) {
        var request = client.get().uri("/api/internal/sessions/{sessionId}/field-data", session);
        if (token != null) request.headers(headers -> headers.setBearerAuth(token));
        return request.exchange();
    }

    private WebTestClient.ResponseSpec create(Object body) {
        var csrf = client.get().uri("/api/user/csrf").exchange()
                .expectStatus().isOk().expectBody().returnResult();
        var csrfData = mapper.readTree(csrf.getResponseBody()).path("data");
        return client.post().uri("/api/sessions").contentType(MediaType.APPLICATION_JSON)
                .headers(headers -> headers.setBearerAuth(accessToken))
                .cookie("XSRF-TOKEN", csrf.getResponseCookies().getFirst("XSRF-TOKEN").getValue())
                .header(csrfData.path("headerName").asString(), csrfData.path("token").asString())
                .bodyValue(body).exchange();
    }

    private long createSession(Object body) {
        var result = create(body).expectStatus().isCreated().expectBody().returnResult();
        return Long.parseLong(mapper.readTree(result.getResponseBody()).path("data").path("sessionId").asString());
    }

    private long id(String sql) {
        return database.sql(sql).mapValue(Long.class).one().block(TIMEOUT);
    }

    private long data(long userId) {
        return database.sql("INSERT INTO field_data(user_id, title) VALUES (:owner, '현장 자료') RETURNING id")
                .bind("owner", userId).mapValue(Long.class).one().block(TIMEOUT);
    }

    private void addQuestion(long data, String field, String question) {
        database.sql("""
                INSERT INTO field_data_qa_items (field_data_id, persona_field_id, question_text, answer_text,
                                                source_type, embedding_model, embedding)
                SELECT :data, f.persona_field_id, :question, '현장 답변', 'REVIEW', 'BAAI/bge-m3',
                       CAST('[1' || repeat(',0', 1023) || ']' AS public.vector)
                FROM persona_fields f WHERE f.code = :field
                """).bind("data", data).bind("question", question).bind("field", field).then().block(TIMEOUT);
    }

    private long linkCount(long session) {
        return database.sql("SELECT count(*) FROM session_persona_field_data_links WHERE session_id=:id")
                .bind("id", session).mapValue(Long.class).one().block(TIMEOUT);
    }

    private Map<String, Object> rowCounts() {
        return database.sql("""
                SELECT (SELECT count(*) FROM sessions) AS sessions,
                       (SELECT count(*) FROM session_personas) AS participants,
                       (SELECT count(*) FROM session_persona_field_data_links) AS links
                """).fetch().one().block(TIMEOUT);
    }
}
