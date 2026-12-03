package com.ptssam.backendapi.domain.fielddata;

import com.ptssam.backendapi.domain.fielddata.dto.FieldDataModels.QaInput;
import com.ptssam.backendapi.domain.fielddata.entity.FieldQuestionSource;
import com.ptssam.backendapi.domain.fielddata.repository.FieldDataRepository;
import com.ptssam.backendapi.global.security.JwtService;
import com.ptssam.backendapi.support.TestHttp;
import io.r2dbc.spi.R2dbcException;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.http.MediaType;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.context.TestPropertySource;
import org.springframework.test.web.reactive.server.WebTestClient;
import org.springframework.transaction.ReactiveTransactionManager;
import org.springframework.transaction.reactive.TransactionalOperator;
import reactor.core.publisher.Mono;
import reactor.core.publisher.Sinks;
import reactor.netty.DisposableServer;
import reactor.netty.http.server.HttpServer;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.ObjectMapper;
import tools.jackson.databind.json.JsonMapper;

import java.time.Duration;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;
import java.util.stream.Collectors;
import java.util.stream.IntStream;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.assertj.core.data.Offset.offset;

@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT, properties = {
        "spring.sql.init.data-locations=classpath:db/local/session-seed.sql,classpath:fixtures/session-personas.sql"
})
@ActiveProfiles({"local", "test"})
@TestPropertySource("classpath:application-test.properties")
@DisplayName("[API] 현장데이터 · 직접 입력과 벡터 저장")
class FieldDataIntegrationTest {
    private static final Duration TIMEOUT = Duration.ofSeconds(10);
    private static final String TOKEN = "field-test-worker";
    private static final String MODEL = "BAAI/bge-m3";
    private static final String TECH_QUESTION = "기술 검증 질문";
    private static final String FINANCE_QUESTION = "재무 검증 질문";
    private static final String PAUSED_QUESTION = "출처 삭제 경합 질문";
    private static final int DIMENSIONS = 1024;
    private static final AtomicInteger EMBEDDING_REQUESTS = new AtomicInteger();
    private static final AtomicReference<EmbeddingPause> EMBEDDING_PAUSE = new AtomicReference<>();
    private static DisposableServer embeddingServer;

    @Autowired private DatabaseClient db;
    @Autowired private FieldDataRepository repository;
    @Autowired private ReactiveTransactionManager transactionManager;
    @Autowired private JwtService jwt;
    @Autowired private ObjectMapper mapper;
    @LocalServerPort private int port;
    private WebTestClient client;
    private String ownerToken;
    private String otherToken;
    private long technology;
    private long finance;

    @DynamicPropertySource
    static void embeddingProperties(DynamicPropertyRegistry registry) {
        var json = JsonMapper.builder().build();
        // 질문 원문에 따라 방향과 길이가 다른 벡터를 반환한다.
        String defaultItem = embeddingItem(json, 3f, 4f);
        String financeItem = embeddingItem(json, 0f, -4f);
        embeddingServer = HttpServer.create().host("127.0.0.1").port(0).route(routes ->
                routes.post("/v1/embed", (request, response) -> request.receive().aggregate().asString()
                        .flatMap(body -> {
                            EMBEDDING_REQUESTS.incrementAndGet();
                            if (!("Bearer " + TOKEN).equals(request.requestHeaders().get("Authorization"))) {
                                return response.status(401).send().then();
                            }
                            JsonNode texts = json.readTree(body).path("texts");
                            String reply = texts.values().stream()
                                    .map(text -> FINANCE_QUESTION.equals(text.asString()) ? financeItem : defaultItem)
                                    .collect(Collectors.joining(",", "{\"data\":[", "]}"));
                            EmbeddingPause pause = EMBEDDING_PAUSE.get();
                            if (pause != null && texts.size() == 1 && PAUSED_QUESTION.equals(texts.get(0).asString())) {
                                pause.received().complete(null);
                                return response.header("Content-Type", "application/json")
                                        .sendString(pause.resume().asMono().thenReturn(reply)).then();
                            }
                            return response.header("Content-Type", "application/json")
                                    .sendString(Mono.just(reply)).then();
                        }))).bindNow(TIMEOUT);
        registry.add("app.field-data.embedding-url", () -> TestHttp.baseUrl(embeddingServer.port()) + "/v1/embed");
        registry.add("app.field-data.embedding-token", () -> TOKEN);
    }

    @AfterAll
    static void stopServer() {
        if (embeddingServer != null) embeddingServer.disposeNow();
    }

    @BeforeEach
    void prepare() {
        client = TestHttp.client(port, TIMEOUT);
        ownerToken = jwt.createAccessToken(number("SELECT user_id FROM projects WHERE id = 1"), 0);
        otherToken = jwt.createAccessToken(number("SELECT user_id FROM projects WHERE id = 2"), 0);
        technology = number("SELECT persona_field_id FROM persona_fields WHERE code = 'TECHNOLOGY'");
        finance = number("SELECT persona_field_id FROM persona_fields WHERE code = 'FINANCE'");
    }

    @Test
    @DisplayName("질문별 벡터를 정규화해 저장하고 타인과 삭제 자료의 상세 조회를 차단한다")
    void savesAndProtectsData() {
        String id = createData(ownerToken, null, "소유권 검증 자료",
                List.of(qa(technology, TECH_QUESTION), qa(finance, FINANCE_QUESTION)));
        var vectors = db.sql("""
                SELECT q.question_text, vector_dims(q.embedding) AS dimensions, vector_norm(q.embedding) AS norm,
                       (q.embedding::real[])[1] AS x, (q.embedding::real[])[2] AS y
                FROM field_data_qa_items q WHERE q.field_data_id = :id ORDER BY q.id
                """).bind("id", Long.parseLong(id))
                .map((row, metadata) -> new StoredVector(row.get("question_text", String.class),
                        row.get("dimensions", Integer.class), row.get("norm", Double.class),
                        row.get("x", Float.class), row.get("y", Float.class)))
                .all().collectList().block(TIMEOUT);
        assertThat(vectors).allSatisfy(vector -> {
            assertThat(vector.dimensions()).isEqualTo(DIMENSIONS);
            assertThat(vector.norm()).isCloseTo(1d, offset(0.000001d));
        }).satisfiesExactly(
                vector -> {
                    assertThat(vector.question()).isEqualTo(TECH_QUESTION);
                    assertThat(vector.x()).isEqualTo(0.6f);
                    assertThat(vector.y()).isEqualTo(0.8f);
                },
                vector -> {
                    assertThat(vector.question()).isEqualTo(FINANCE_QUESTION);
                    assertThat(vector.x()).isZero();
                    assertThat(vector.y()).isEqualTo(-1f);
                });
        client.get().uri("/api/field-data/{id}", id).headers(headers -> headers.setBearerAuth(ownerToken))
                .exchange().expectStatus().isOk().expectBody().jsonPath("$.data.qaItems[0].question").isEqualTo(TECH_QUESTION);
        client.get().uri("/api/field-data/{id}", id).headers(headers -> headers.setBearerAuth(otherToken))
                .exchange().expectStatus().isNotFound();
        mutate("DELETE", "/api/field-data/" + id, ownerToken, null).expectStatus().isNoContent();
        client.get().uri("/api/field-data/{id}", id).headers(headers -> headers.setBearerAuth(ownerToken))
                .exchange().expectStatus().isNotFound();
    }

    @Test
    @DisplayName("사용자 소유 자료만 목록에 표시하며 익명 조회를 거절한다")
    void limitsListToOwner() {
        String own = createData(ownerToken, null, "내 자료", List.of(qa(technology, "내 질문")));
        String other = createData(otherToken, 2L, "다른 사람 자료", List.of(qa(finance, "다른 질문")));
        JsonNode owned = data(client.get().uri("/api/field-data").headers(headers -> headers.setBearerAuth(ownerToken))
                .exchange().expectStatus().isOk());
        assertThat(owned.values().stream().map(item -> item.path("fieldDataId").asString())).contains(own).doesNotContain(other);
        client.get().uri("/api/field-data").exchange().expectStatus().isUnauthorized();
    }

    @Test
    @DisplayName("타인의 출처는 임베딩 전에 거절하고 잘못된 분야는 등록 전체를 롤백한다")
    void validatesSourceAndRollsBackOnBadField() {
        long count = number("SELECT count(*) FROM field_data");
        int requestsBeforeInvalidSource = EMBEDDING_REQUESTS.get();
        mutate("POST", "/api/field-data", ownerToken, Map.of("title", "타인 출처", "sourceProjectId", 2,
                "qaItems", List.of(qa(technology, "출처를 확인할 질문")))).expectStatus().isNotFound();
        assertThat(EMBEDDING_REQUESTS.get()).isEqualTo(requestsBeforeInvalidSource);
        mutate("POST", "/api/field-data", ownerToken, Map.of("title", "롤백 자료", "qaItems",
                List.of(qa(technology, "정상 질문"), qa(99999, "분야가 잘못된 질문")))).expectStatus().isBadRequest();
        assertThat(number("SELECT count(*) FROM field_data")).isEqualTo(count);
    }

    @Test
    @DisplayName("임베딩 응답을 기다리는 사이 출처 프로젝트가 삭제되면 404로 거절하고 저장하지 않는다")
    void rejectsSourceDeletedDuringEmbedding() throws Exception {
        long projectId = number("""
                INSERT INTO projects (user_id, title, status)
                SELECT user_id, '출처 삭제 경합 테스트 프로젝트', 'READY'::project_status FROM projects WHERE id = 1
                RETURNING id
                """);
        var pause = new EmbeddingPause(new CompletableFuture<>(), Sinks.empty());
        EMBEDDING_PAUSE.set(pause);
        try (var requests = Executors.newVirtualThreadPerTaskExecutor()) {
            var registration = requests.submit(() ->
                    mutate("POST", "/api/field-data", ownerToken, Map.of("title", "출처 삭제 경합 자료",
                            "sourceProjectId", projectId, "qaItems", List.of(qa(technology, PAUSED_QUESTION))))
                            .expectStatus().isNotFound());
            try {
                // 소유권 사전 검사가 통과한 뒤 임베딩 응답을 보내기 전에 실제 삭제 API를 호출한다.
                pause.received().get(TIMEOUT.toSeconds(), TimeUnit.SECONDS);
                mutate("DELETE", "/api/project/" + projectId, ownerToken, null).expectStatus().isOk();
            } finally {
                pause.resume().tryEmitEmpty();
            }
            registration.get(TIMEOUT.toSeconds(), TimeUnit.SECONDS);
        } finally {
            EMBEDDING_PAUSE.compareAndSet(pause, null);
        }
        Long saved = db.sql("SELECT count(*) FROM field_data WHERE source_project_id = :id")
                .bind("id", projectId).mapValue(Long.class).one().block(TIMEOUT);
        assertThat(saved).isZero();
    }

    @Test
    @DisplayName("현장 질문 저장 트랜잭션이 끝날 때까지 분야 비활성화가 기다린다")
    void holdsActiveFieldLockUntilTransactionEnds() throws Exception {
        long userId = number("SELECT user_id FROM projects WHERE id = 1");
        var transactions = TransactionalOperator.create(transactionManager);
        var rowsInserted = new CompletableFuture<Long>();
        Sinks.Empty<Void> release = Sinks.empty();
        String vector = IntStream.range(0, DIMENSIONS).mapToObj(index -> index == 0 ? "1" : "0")
                .collect(Collectors.joining(",", "[", "]"));
        var registration = transactions.execute(status -> {
            status.setRollbackOnly();
            return repository.insert(userId, "분야 잠금 테스트", null, "UNKNOWN")
                    .flatMap(id -> repository.insertItem(id,
                            new QaInput(technology, "잠금 테스트 질문", null, FieldQuestionSource.REVIEW, null), MODEL, vector))
                    .doOnNext(rowsInserted::complete).doOnError(rowsInserted::completeExceptionally)
                    .then(release.asMono());
        }).then().toFuture();
        try {
            assertThat(rowsInserted.get(TIMEOUT.toSeconds(), TimeUnit.SECONDS)).isEqualTo(1);
            assertThatThrownBy(() -> transactions.execute(status -> {
                status.setRollbackOnly();
                return db.sql("SET LOCAL lock_timeout = '250ms'").then()
                        .then(db.sql("UPDATE persona_fields SET is_active = false WHERE persona_field_id = :id")
                                .bind("id", technology).fetch().rowsUpdated());
            }).then().block(TIMEOUT)).hasRootCauseInstanceOf(R2dbcException.class)
                    .rootCause().isInstanceOfSatisfying(R2dbcException.class, error -> assertThat(error.getSqlState()).isEqualTo("55P03"));
        } finally {
            release.tryEmitEmpty();
            registration.get(TIMEOUT.toSeconds(), TimeUnit.SECONDS);
        }
    }

    private WebTestClient.ResponseSpec mutate(String method, String path, String token, Object body) {
        var response = client.get().uri("/api/user/csrf").exchange().expectStatus().isOk().expectBody().returnResult();
        JsonNode csrf = mapper.readTree(response.getResponseBody()).path("data");
        var request = client.method(org.springframework.http.HttpMethod.valueOf(method)).uri(path)
                .contentType(MediaType.APPLICATION_JSON)
                .cookie("XSRF-TOKEN", response.getResponseCookies().getFirst("XSRF-TOKEN").getValue())
                .header(csrf.path("headerName").asString(), csrf.path("token").asString())
                .headers(headers -> headers.setBearerAuth(token));
        return (body == null ? request : request.bodyValue(body)).exchange();
    }

    private String createData(String token, Long projectId, String title, List<Map<String, Object>> questions) {
        var body = new java.util.HashMap<String, Object>();
        body.put("title", title);
        body.put("sourceProjectId", projectId);
        body.put("qaItems", questions);
        return data(mutate("POST", "/api/field-data", token, body).expectStatus().isCreated())
                .path("summary").path("fieldDataId").asString();
    }

    private JsonNode data(WebTestClient.ResponseSpec response) {
        return mapper.readTree(response.expectBody().returnResult().getResponseBody()).path("data");
    }

    private long number(String sql) {
        return db.sql(sql).mapValue(Long.class).one().block(TIMEOUT);
    }

    private static Map<String, Object> qa(long field, String question) {
        return Map.of("personaFieldId", field, "question", question, "answer", "답변", "sourceType", "REVIEW");
    }

    private static String embeddingItem(ObjectMapper json, float x, float y) {
        var vector = IntStream.range(0, DIMENSIONS).mapToObj(index -> index == 0 ? x : index == 1 ? y : 0f).toList();
        return json.writeValueAsString(Map.of("model_id", MODEL, "dimensions", DIMENSIONS, "vector", vector));
    }

    private record EmbeddingPause(CompletableFuture<Void> received, Sinks.Empty<Void> resume) {}
    private record StoredVector(String question, int dimensions, double norm, float x, float y) {}
}
