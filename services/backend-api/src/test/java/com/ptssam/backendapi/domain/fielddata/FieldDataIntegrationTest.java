package com.ptssam.backendapi.domain.fielddata;

import com.ptssam.backendapi.domain.fielddata.dto.FieldDataModels.QaInput;
import com.ptssam.backendapi.domain.fielddata.entity.FieldQuestionSource;
import com.ptssam.backendapi.domain.fielddata.repository.FieldDataRepository;
import com.ptssam.backendapi.domain.fielddata.repository.FieldDataSearchRepository;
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
import java.util.UUID;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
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
    private static final AtomicBoolean EMBEDDING_UNAVAILABLE = new AtomicBoolean();
    private static final AtomicInteger EMBEDDING_REQUESTS = new AtomicInteger();
    private static final AtomicReference<EmbeddingPause> EMBEDDING_PAUSE = new AtomicReference<>();
    private static DisposableServer embeddingServer;

    @Autowired private DatabaseClient db;
    @Autowired private FieldDataRepository repository;
    @Autowired private FieldDataSearchRepository searchRepository;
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
                            if (EMBEDDING_UNAVAILABLE.get()) return response.status(503).send().then();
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

    @Test
    @DisplayName("내 휴지통을 삭제 최신순으로 조회하고 복구하면 일반 목록에 돌아온다")
    void managesOwnedTrash() {
        String first = createData(ownerToken, null, "첫 삭제 자료", List.of(qa(technology, "첫 질문")));
        String second = createData(ownerToken, null, "다음 삭제 자료", List.of(qa(technology, "둘째 질문")));
        String foreign = createData(otherToken, null, "타인 삭제 자료", List.of(qa(finance, "타인 질문")));

        get("/api/field-data/" + first, ownerToken).expectStatus().isOk()
                .expectBody().jsonPath("$.data.summary.result").isEqualTo("UNKNOWN");
        mutate("PATCH", "/api/field-data/" + first, ownerToken, Map.of("title", "  수정한 이름  ", "result", "WIN"))
                .expectStatus().isOk().expectBody()
                .jsonPath("$.data.summary.result").isEqualTo("WIN")
                .jsonPath("$.data.summary.title").isEqualTo("수정한 이름");
        mutate("PATCH", "/api/field-data/" + first, ownerToken, Map.of("result", "DRAW")).expectStatus().isBadRequest();
        mutate("PATCH", "/api/field-data/" + first, ownerToken, Map.of("title", "  ")).expectStatus().isBadRequest();
        mutate("PATCH", "/api/field-data/" + first, otherToken, Map.of("result", "LOSE")).expectStatus().isNotFound();

        mutate("DELETE", "/api/field-data/" + first, ownerToken, null).expectStatus().isNoContent();
        mutate("DELETE", "/api/field-data/" + second, ownerToken, null).expectStatus().isNoContent();
        mutate("DELETE", "/api/field-data/" + foreign, otherToken, null).expectStatus().isNoContent();
        var firstPageItem = data(get("/api/field-data/trash?page=0&size=1", ownerToken).expectStatus().isOk()).get(0);
        assertThat(firstPageItem.path("fieldDataId").asString()).isEqualTo(second);
        assertThat(firstPageItem.path("qaCount").asInt()).isEqualTo(1);
        String before = firstPageItem.path("deletedAt").asString();
        assertThat(before).isNotBlank();
        get("/api/field-data/trash?page=1&size=1", ownerToken).expectStatus().isOk().expectBody()
                .jsonPath("$.data[0].fieldDataId").isEqualTo(first);
        var trash = data(get("/api/field-data/trash", ownerToken).expectStatus().isOk());
        assertThat(trash.values().stream().map(item -> item.path("fieldDataId").asString())).doesNotContain(foreign);
        get("/api/field-data/trash?size=51", ownerToken).expectStatus().isBadRequest();
        mutate("PATCH", "/api/field-data/" + first, ownerToken, Map.of("result", "LOSE")).expectStatus().isNotFound();
        mutate("POST", "/api/field-data/" + first + "/restore", otherToken, null).expectStatus().isNotFound();
        mutate("POST", "/api/field-data/" + second + "/restore", ownerToken, null).expectStatus().isNoContent();
        client.get().uri(builder -> builder.path("/api/field-data/trash").queryParam("size", 1)
                        .queryParam("beforeDeletedAt", "{before}").queryParam("beforeId", second).build(before))
                .headers(headers -> headers.setBearerAuth(ownerToken))
                .exchange().expectStatus().isOk().expectBody().jsonPath("$.data[0].fieldDataId").isEqualTo(first);
        mutate("DELETE", "/api/field-data/" + second, ownerToken, null).expectStatus().isNoContent();
        mutate("POST", "/api/field-data/" + first + "/restore", ownerToken, null).expectStatus().isNoContent();
        get("/api/field-data/" + first, ownerToken).expectStatus().isOk()
                .expectBody().jsonPath("$.data.summary.result").isEqualTo("WIN");
        var rows = data(get("/api/field-data", ownerToken).expectStatus().isOk());
        assertThat(rows.values().stream().map(item -> item.path("fieldDataId").asString()))
                .contains(first).doesNotContain(second, foreign);
    }

    @Test
    @DisplayName("질문과 검색 벡터가 함께 바뀌며 삭제·복구가 검색에 반영돼도 완료 보고서는 보존된다")
    void syncsSearchAndKeepsReport() {
        String id = createData(ownerToken, 1L, "검색과 기록 자료", List.of(qa(technology, TECH_QUESTION)));
        String path = "/api/field-data/" + id;
        String q1 = data(get(path, ownerToken).expectStatus().isOk())
                .path("qaItems").get(0).path("fieldQuestionId").asString();
        long persona = number("SELECT persona_id FROM personas WHERE name = '위원-3-TECHNOLOGY'");
        db.sql("UPDATE personas SET prompt = NULL, field_data_id = :id WHERE persona_id = :persona")
                .bind("id", Long.parseLong(id)).bind("persona", persona).fetch().rowsUpdated().block(TIMEOUT);
        UUID job = db.sql("""
                UPDATE persona_generation_jobs SET status = 'DISPATCHED', attempt_no = 2, completed_at = NULL
                WHERE persona_set_id = 3 RETURNING persona_generation_job_id
                """).mapValue(UUID.class).one().block(TIMEOUT);
        for (int round = 0; round < 2; round++) {
            long session = number("""
                    INSERT INTO sessions (project_id, user_id, status, persona_set_id, started_at, ended_at)
                    SELECT id, user_id, 'ENDED', 3, now(), now() FROM projects WHERE id = 1 RETURNING id
                    """);
            db.sql("INSERT INTO session_personas VALUES (:session, :persona)")
                    .bind("session", session).bind("persona", persona).fetch().rowsUpdated().block(TIMEOUT);
            db.sql("INSERT INTO session_persona_field_data_links VALUES (:session, :persona, :id)")
                    .bind("session", session).bind("persona", persona).bind("id", Long.parseLong(id))
                    .fetch().rowsUpdated().block(TIMEOUT);
            db.sql("INSERT INTO evaluation_jobs (session_id) VALUES (:session)")
                    .bind("session", session).fetch().rowsUpdated().block(TIMEOUT);
            db.sql("""
                    INSERT INTO session_reports (session_id, report_version, report)
                    VALUES (:session, 'v1', jsonb_build_object('question', :question, 'answer', '기존 답변', 'feedback', '기존 피드백'))
                    """).bind("session", session).bind("question", TECH_QUESTION).fetch().rowsUpdated().block(TIMEOUT);
        }
        var snapshots = savedReports();
        get(path, ownerToken).expectStatus().isOk()
                .expectBody().jsonPath("$.data.linkedPersonaCount").isEqualTo(1);
        int before = EMBEDDING_REQUESTS.get();
        mutate("POST", path + "/qa", otherToken, qa(technology, "타인 수정")).expectStatus().isNotFound();
        mutate("PATCH", path + "/qa/" + q1, otherToken, qa(technology, "타인 수정")).expectStatus().isNotFound();
        mutate("DELETE", path + "/qa/" + q1, otherToken, null).expectStatus().isNotFound();
        assertThat(EMBEDDING_REQUESTS.get()).isEqualTo(before);
        mutate("DELETE", path + "/qa/" + q1, ownerToken, null).expectStatus().isEqualTo(409);

        var edited = data(mutate("PATCH", path + "/qa/" + q1, ownerToken,
                Map.of("personaFieldId", technology, "question", FINANCE_QUESTION, "answer", "새 답변")).expectStatus().isOk());
        assertThat(edited.path("qaItems").get(0).path("fieldQuestionId").asString()).isEqualTo(q1);
        assertThat(edited.path("qaItems").get(0).path("sourceType").asString()).isEqualTo("REVIEW");
        String query = IntStream.range(0, DIMENSIONS).mapToObj(n -> n == 1 ? "-1" : "0")
                .collect(Collectors.joining(",", "[", "]"));
        assertThat(searchRepository.findSelected(job, 2, persona).block(TIMEOUT)).isNull();
        updateGenerationFixtureVersion(persona);
        var matches = searchRepository.search(job, 2, persona, MODEL, query).block(TIMEOUT);
        assertThat(matches).filteredOn(hit -> hit.fieldDataId().equals(id)).singleElement().satisfies(hit -> {
            assertThat(hit.fieldQuestionId()).isEqualTo(q1);
            assertThat(hit.text()).isEqualTo(FINANCE_QUESTION);
            assertThat(hit.answer()).isEqualTo("새 답변");
            assertThat(hit.score()).isCloseTo(1d, offset(0.00001));
        });
        assertThat(searchRepository.findSelected(job, 2, persona).block(TIMEOUT)).contains(FINANCE_QUESTION);

        var added = data(mutate("POST", path + "/qa", ownerToken, qa(technology, "추가 질문")).expectStatus().isCreated());
        String q2 = added.path("qaItems").get(1).path("fieldQuestionId").asString();
        mutate("DELETE", path + "/qa/" + q2, ownerToken, null).expectStatus().isNoContent();
        updateGenerationFixtureVersion(persona);
        assertThat(searchRepository.findSelected(job, 2, persona).block(TIMEOUT)).doesNotContain("추가 질문");
        mutate("DELETE", path, ownerToken, null).expectStatus().isNoContent();
        mutate("POST", path + "/qa", ownerToken, qa(technology, "삭제 상태 수정")).expectStatus().isNotFound();
        assertThat(searchRepository.search(job, 2, persona, MODEL, query).block(TIMEOUT)).isNull();
        assertThat(searchRepository.findSelected(job, 2, persona).block(TIMEOUT)).isNull();
        mutate("POST", path + "/restore", ownerToken, null).expectStatus().isNoContent();
        updateGenerationFixtureVersion(persona);
        assertThat(searchRepository.search(job, 2, persona, MODEL, query).block(TIMEOUT)).isEqualTo(matches);
        assertThat(savedReports()).isEqualTo(snapshots);
    }

    @Test
    @DisplayName("마지막 두 질문을 동시에 삭제하면 하나만 삭제되고 나머지는 409를 반환한다")
    void keepsOneQuestionWhenDeletedConcurrently() throws Exception {
        String id = createData(ownerToken, null, "동시 삭제 자료",
                List.of(qa(technology, "첫 번째 질문"), qa(technology, "두 번째 질문")));
        String path = "/api/field-data/" + id;
        var questions = data(get(path, ownerToken).expectStatus().isOk()).path("qaItems");
        String first = questions.get(0).path("fieldQuestionId").asString();
        String second = questions.get(1).path("fieldQuestionId").asString();
        try (var requests = Executors.newVirtualThreadPerTaskExecutor()) {
            var start = new java.util.concurrent.CountDownLatch(1);
            var one = requests.submit(() -> {
                start.await();
                return rawStatus(mutate("DELETE", path + "/qa/" + first, ownerToken, null));
            });
            var two = requests.submit(() -> {
                start.await();
                return rawStatus(mutate("DELETE", path + "/qa/" + second, ownerToken, null));
            });
            start.countDown();
            assertThat(List.of(one.get(10, TimeUnit.SECONDS), two.get(10, TimeUnit.SECONDS)))
                    .containsExactlyInAnyOrder(204, 409);
        }
        get(path, ownerToken).expectStatus().isOk().expectBody().jsonPath("$.data.qaItems.length()").isEqualTo(1);
    }

    private static int rawStatus(WebTestClient.ResponseSpec response) {
        return response.expectBody().returnResult().getStatus().value();
    }

    @Test
    @DisplayName("비활성 분야 질문도 부분 수정할 수 있고 빠진 답변과 명시적 null을 구분한다")
    void patchesLegacyQuestionWithoutDroppingAnswer() {
        String id = createData(ownerToken, null, "구버전 분야 자료", List.of(qa(technology, TECH_QUESTION)));
        String base = "/api/field-data/" + id;
        String q = data(get(base, ownerToken).expectStatus().isOk()).path("qaItems").get(0)
                .path("fieldQuestionId").asString();
        db.sql("UPDATE persona_fields SET is_active = false WHERE persona_field_id = :id")
                .bind("id", technology).fetch().rowsUpdated().block(TIMEOUT);
        try {
            mutate("PATCH", base + "/qa/" + q, ownerToken, Map.of("question", "새 질문"))
                    .expectStatus().isOk().expectBody().jsonPath("$.data.qaItems[0].answer").isEqualTo("답변");
            int before = EMBEDDING_REQUESTS.get();
            mutate("PATCH", base + "/qa/" + q, ownerToken, mapper.readTree("{\"answer\":null}"))
                    .expectStatus().isOk().expectBody().jsonPath("$.data.qaItems[0].answer").doesNotExist();
            assertThat(EMBEDDING_REQUESTS.get()).isEqualTo(before);
        } finally {
            db.sql("UPDATE persona_fields SET is_active = true WHERE persona_field_id = :id")
                    .bind("id", technology).fetch().rowsUpdated().block(TIMEOUT);
        }
    }

    @Test
    @DisplayName("같은 본문 재전송은 임베딩 장애 중에도 성공하며 자료 버전을 유지한다")
    void keepsVersionOnQuestionPatchReplay() {
        String id = createData(ownerToken, null, "질문 중복 수정 자료", List.of(qa(technology, TECH_QUESTION)));
        String base = "/api/field-data/" + id;
        String question = data(get(base, ownerToken).expectStatus().isOk()).path("qaItems").get(0)
                .path("fieldQuestionId").asString();
        String path = base + "/qa/" + question;
        long initial = number("SELECT question_version FROM field_data WHERE id=" + id);
        int before = EMBEDDING_REQUESTS.get();
        mutate("PATCH", path, ownerToken,
                Map.of("personaFieldId", finance, "question", FINANCE_QUESTION, "answer", "수정한 답변"))
                .expectStatus().isOk();
        assertThat(EMBEDDING_REQUESTS.get()).isEqualTo(before + 1);

        EMBEDDING_UNAVAILABLE.set(true);
        try {
            mutate("PATCH", path, ownerToken,
                    Map.of("personaFieldId", finance, "question", " " + FINANCE_QUESTION + " ", "answer", " 수정한 답변 "))
                    .expectStatus().isOk().expectBody()
                    .jsonPath("$.data.qaItems[0].question").isEqualTo(FINANCE_QUESTION)
                    .jsonPath("$.data.qaItems[0].answer").isEqualTo("수정한 답변");
            assertThat(EMBEDDING_REQUESTS.get()).isEqualTo(before + 1);
            mutate("PATCH", path, ownerToken, Map.of("question", "본문을 실제로 바꾸는 요청"))
                    .expectStatus().isEqualTo(503);
            assertThat(EMBEDDING_REQUESTS.get()).isEqualTo(before + 2);
        } finally {
            EMBEDDING_UNAVAILABLE.set(false);
        }
        assertThat(number("SELECT question_version FROM field_data WHERE id=" + id)).isEqualTo(initial + 1);
        mutate("PATCH", path, ownerToken, Map.of("personaFieldId", Long.MAX_VALUE)).expectStatus().isBadRequest();
        assertThat(number("SELECT question_version FROM field_data WHERE id=" + id)).isEqualTo(initial + 1);
    }

    @Test
    @DisplayName("임베딩을 기다리는 동안 자료 잠금을 풀고 다른 답변 수정을 보존한다")
    void doesNotHoldDataLockWhileEmbedding() throws Exception {
        String id = createData(ownerToken, null, "임베딩 대기 자료", List.of(qa(technology, TECH_QUESTION)));
        String base = "/api/field-data/" + id;
        String questionId = data(get(base, ownerToken).expectStatus().isOk()).path("qaItems").get(0)
                .path("fieldQuestionId").asString();
        String path = base + "/qa/" + questionId;
        long initial = number("SELECT question_version FROM field_data WHERE id=" + id);
        var pause = new EmbeddingPause(new CompletableFuture<>(), Sinks.empty());
        EMBEDDING_PAUSE.set(pause);
        try (var tasks = Executors.newVirtualThreadPerTaskExecutor()) {
            var pending = tasks.submit(() -> mutate("PATCH", path, ownerToken, Map.of("question", PAUSED_QUESTION))
                    .expectStatus().isOk().expectBody()
                    .jsonPath("$.data.qaItems[0].question").isEqualTo(PAUSED_QUESTION)
                    .jsonPath("$.data.qaItems[0].answer").isEqualTo("대기 중 저장한 답변"));
            try {
                pause.received().get(TIMEOUT.toSeconds(), TimeUnit.SECONDS);
                var concurrent = tasks.submit(() -> mutate("PATCH", path, ownerToken, Map.of("answer", "대기 중 저장한 답변"))
                        .expectStatus().isOk().expectBody().jsonPath("$.data.qaItems[0].question").isEqualTo(TECH_QUESTION));
                concurrent.get(5, TimeUnit.SECONDS);
                assertThat(number("SELECT question_version FROM field_data WHERE id=" + id)).isEqualTo(initial + 1);
            } finally {
                pause.resume().tryEmitEmpty();
            }
            pending.get(TIMEOUT.toSeconds(), TimeUnit.SECONDS);
        } finally {
            EMBEDDING_PAUSE.compareAndSet(pause, null);
        }
        assertThat(number("SELECT question_version FROM field_data WHERE id=" + id)).isEqualTo(initial + 2);
    }

    // 다음 생성 요청에서 새 위원에 고정하는 자료 버전을 테스트 작업에 반영한다.
    private void updateGenerationFixtureVersion(long persona) {
        db.sql("""
                UPDATE personas p SET field_data_question_version = d.question_version
                FROM field_data d WHERE p.persona_id = :id AND d.id = p.field_data_id
                """).bind("id", persona).then().block(TIMEOUT);
    }

    private List<String> savedReports() {
        return db.sql("SELECT report::text FROM session_reports ORDER BY session_id")
                .mapValue(String.class).all().collectList().block(TIMEOUT);
    }

    private WebTestClient.ResponseSpec get(String path, String token) {
        return client.get().uri(path)
                .headers(headers -> headers.setBearerAuth(token)).exchange();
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
