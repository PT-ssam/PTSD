package com.ptssam.backendapi.domain.sessions;

import com.ptssam.backendapi.domain.sessions.dto.SessionDisconnectCheckpoint;

import com.ptssam.backendapi.support.TestHttp;
import com.ptssam.backendapi.domain.projects.repository.ProjectRepository;
import com.ptssam.backendapi.domain.sessions.service.SessionService;
import com.ptssam.backendapi.domain.sessions.websocket.SessionWebSocketHandler;
import com.ptssam.backendapi.domain.sessions.websocket.SessionWebSocketHandler.SessionPrincipal;
import com.ptssam.backendapi.global.security.JwtService;
import io.netty.buffer.ByteBufUtil;
import io.netty.buffer.Unpooled;
import io.netty.handler.codec.http.websocketx.BinaryWebSocketFrame;
import io.netty.handler.codec.http.websocketx.CloseWebSocketFrame;
import io.netty.handler.codec.http.websocketx.TextWebSocketFrame;
import io.netty.handler.codec.http.websocketx.WebSocketFrame;
import io.netty.util.concurrent.PromiseCombiner;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Nested;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.data.redis.core.ReactiveStringRedisTemplate;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.context.TestPropertySource;
import org.springframework.test.context.bean.override.mockito.MockitoSpyBean;
import org.springframework.test.web.reactive.server.WebTestClient;
import org.springframework.transaction.ReactiveTransactionManager;
import org.springframework.transaction.reactive.TransactionalOperator;
import org.springframework.web.reactive.socket.CloseStatus;
import org.springframework.web.reactive.socket.HandshakeInfo;
import org.springframework.web.reactive.socket.WebSocketMessage;
import org.springframework.web.reactive.socket.WebSocketSession;
import org.springframework.web.reactive.socket.client.ReactorNettyWebSocketClient;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;
import reactor.core.publisher.Sinks;
import reactor.netty.DisposableServer;
import reactor.netty.http.websocket.WebsocketOutbound;
import reactor.netty.http.server.HttpServer;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.ObjectMapper;

import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.WebSocket;
import java.nio.ByteBuffer;
import java.time.Duration;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Queue;
import java.util.concurrent.ConcurrentLinkedQueue;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CompletionStage;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.doAnswer;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT, properties = {
        "spring.sql.init.data-locations=classpath:db/local/session-seed.sql,classpath:fixtures/session-personas.sql",
        "app.document-jobs.callback-token=test-ai-service",
        "app.ws.resume-timeout=2s", "app.ws.ai-connect-timeout=2s"
})
@ActiveProfiles({"local", "test"})
@TestPropertySource("classpath:application-test.properties")
@DisplayName("[API] 세션 웹소켓 · 접속 인증·AI 중계")
class SessionWebSocketTest {

    private static final Duration TIMEOUT = Duration.ofSeconds(10);
    private static final AtomicBoolean HOLD_UPGRADE = new AtomicBoolean();
    private static final AtomicReference<CompletableFuture<Void>> WATCH_AI_CLOSE = new AtomicReference<>();
    private static final String ORIGIN = "http://localhost:5173";
    private static final String PATH = "/api/ws/sessions/";
    private static final String AI_PATH = "/internal/ws/sessions";
    private static final String DISPATCH_TOKEN = "test-ai-dispatch";
    private static final String FE_EVENT = "{\"v\":1,\"type\":\"answer.finish\",\"data\":{}}";
    private static final String AI_READY = "{\"v\":1,\"type\":\"session.ready\",\"data\":{}}";
    private static final String AI_ACK = "{\"v\":1,\"type\":\"answer.ack\",\"data\":{}}";
    private static final String FE_END = "{\"v\":1,\"type\":\"session.end\",\"data\":{}}";
    private static final String AI_RECOVERED_END = """
            {"v":1,"type":"session.recoveredEnd","data":{"sessionId":"SESSION_ID","roundId":"round-2","reason":"USER","completedTurns":1}}""";
    private static final String AI_RESUME_FAILED = """
            {"v":1,"type":"error","data":{"code":"RESUME_FAILED","fatal":true}}""";
    private static final String FE_PAUSE = "{\"v\":1,\"type\":\"session.pause\",\"data\":{}}";
    private static final String AI_PAUSED = """
            {"v":1,"type":"session.paused","data":{"checkpoint":{"schemaVersion":1,"snapshot":{"nextQuestionNo":5,"roundId":"round-1"}}}}""";
    private static final String AI_RESUMED = "{\"v\":1,\"type\":\"session.resumed\",\"data\":{}}";
    private static final String AI_ENDED = """
            {"v":1,"type":"session.ended","data":{"reason":"USER","completedTurns":1,"mainAsked":1,"followupsAsked":0}}""";
    private static final String AI_EXHAUSTED = """
            {"v":1,"type":"session.ended","data":{"reason":"QUESTIONS_EXHAUSTED","completedTurns":1,"mainAsked":1,"followupsAsked":0}}""";
    private static final Queue<String> AI_TEXT = new ConcurrentLinkedQueue<>();
    private static final Queue<byte[]> AI_AUDIO = new ConcurrentLinkedQueue<>();
    private static final AtomicInteger AI_CONNECTIONS = new AtomicInteger();
    private static final AtomicBoolean REJECT_AI = new AtomicBoolean();
    private static final AtomicReference<String> EXPECTED_AI_AUTH = new AtomicReference<>();
    private static final AtomicReference<String> REJECTED_AI_AUTH = new AtomicReference<>();
    private static final AtomicInteger AI_AUTH_REJECTIONS = new AtomicInteger();
    private static final AtomicReference<String> AI_END_REPLY = new AtomicReference<>();
    private static final AtomicReference<List<String>> AI_ANSWER_REPLIES = new AtomicReference<>();
    private static final AtomicReference<Sinks.One<Void>> AI_TERMINAL_BATCH_WRITTEN = new AtomicReference<>();
    private static final AtomicBoolean AI_ENDS_ON_START = new AtomicBoolean();
    private static final AtomicBoolean AI_CLOSES_AFTER_END = new AtomicBoolean();
    private static final AtomicReference<String> AI_RESUME_REPLY = new AtomicReference<>();
    private static final AtomicReference<reactor.netty.Connection> resumeAiSocket = new AtomicReference<>();
    private static DisposableServer ai;

    @Autowired DatabaseClient database;
    @Autowired ProjectRepository projects;
    @Autowired ReactiveStringRedisTemplate redis;
    @Autowired JwtService jwtService;
    @MockitoSpyBean SessionService sessionService;
    @MockitoSpyBean SessionWebSocketHandler webSocketHandler;
    @Autowired ObjectMapper mapper;
    @Autowired ReactiveTransactionManager transactionManager;
    @LocalServerPort int port;

    private final List<String> keys = new ArrayList<>();
    private WebTestClient http;
    private Long pausedFixtureId;

    @DynamicPropertySource
    static void startAi(DynamicPropertyRegistry registry) {
        // 실제 소켓으로 받은 프레임을 기록하고, 텍스트 응답과 PCM을 돌려준다.
        ai = HttpServer.create().host("127.0.0.1").port(0)
                .route(routes -> routes
                        .route(request -> AI_PATH.equals(request.uri()) && !EXPECTED_AI_AUTH.get().equals(
                                        request.requestHeaders().get(HttpHeaders.AUTHORIZATION)),
                                (request, response) -> {
                                    REJECTED_AI_AUTH.set(request.requestHeaders().get(HttpHeaders.AUTHORIZATION));
                                    AI_AUTH_REJECTIONS.incrementAndGet();
                                    return response.status(401).send();
                                })
                        .route(request -> HOLD_UPGRADE.get() && AI_PATH.equals(request.uri()),
                                (request, response) -> Mono.never())
                        .route(request -> REJECT_AI.get() && AI_PATH.equals(request.uri()),
                                (request, response) -> response.status(503).send())
                        .ws(AI_PATH, (in, out) -> {
                            var closed = WATCH_AI_CLOSE.getAndSet(null);
                            if (closed != null) in.withConnection(channel -> channel.onDispose(() -> closed.complete(null)));
                            AI_CONNECTIONS.incrementAndGet();
                            var replies = in.receiveFrames().<WebSocketFrame>concatMap(frame -> {
                                    if (frame instanceof TextWebSocketFrame text) {
                                        AI_TEXT.add(text.text());
                                        String response;
                                        if (FE_END.equals(text.text()) && AI_END_REPLY.get() == null) {
                                            in.withConnection(reactor.netty.Connection::dispose);
                                            return Mono.empty();
                                        }
                                        if (text.text().contains("\"type\":\"session.resume\"")) {
                                            in.withConnection(resumeAiSocket::set);
                                            response = AI_RESUME_REPLY.get();
                                            if (response.contains("\"type\":\"session.recoveredEnd\"")) {
                                                return Flux.just(new TextWebSocketFrame(response), new TextWebSocketFrame(response));
                                            }
                                        } else if (FE_PAUSE.equals(text.text())) {
                                            response = AI_PAUSED;
                                        } else if (FE_EVENT.equals(text.text())) {
                                            var answers = AI_ANSWER_REPLIES.get();
                                            var batchWritten = AI_TERMINAL_BATCH_WRITTEN.get();
                                            if (batchWritten != null) {
                                                return writeAiTerminalBatch(out, answers, batchWritten).then(Mono.empty());
                                            }
                                            return Flux.fromIterable(answers).map(TextWebSocketFrame::new);
                                        } else if (text.text().contains("\"type\":\"session.start\"")) {
                                            response = AI_ENDS_ON_START.get() ? AI_ENDED : AI_READY;
                                        } else {
                                            response = FE_END.equals(text.text()) ? AI_END_REPLY.get() : AI_ACK;
                                        }
                                        return Mono.just(new TextWebSocketFrame(response));
                                    } else if (frame instanceof BinaryWebSocketFrame binary) {
                                        byte[] pcm = ByteBufUtil.getBytes(binary.content());
                                        AI_AUDIO.add(pcm);
                                        return Mono.just(new BinaryWebSocketFrame(Unpooled.wrappedBuffer(pcm)));
                                    }
                                    return Mono.empty();
                            });
                            return out.sendObject(replies.takeUntil(frame -> frame instanceof TextWebSocketFrame text
                                    && (AI_PAUSED.equals(text.text()) || AI_RESUME_FAILED.equals(text.text())
                                    || (AI_CLOSES_AFTER_END.get()
                                        && text.text().contains("\"type\":\"session.ended\"")))))
                                    .then(out.sendClose());
                        }))
                .bindNow(TIMEOUT);
        registry.add("app.ws.ai-url", () -> "ws://127.0.0.1:" + ai.port() + AI_PATH);
        registry.add("app.ws.allowed-origin", () -> ORIGIN);
        registry.add("app.document-jobs.dispatch.token", () -> DISPATCH_TOKEN);
    }

    private static Mono<Void> writeAiTerminalBatch(WebsocketOutbound out, List<String> answers,
                                                    Sinks.One<Void> batchWritten) {
        return Mono.create(sink -> out.withConnection(connection -> {
            var channel = connection.channel();
            // 모의 AI가 모든 종료 프레임을 한 번에 내보내 BE 응답 전에 순서를 확정한다.
            var writes = new PromiseCombiner(channel.eventLoop());
            answers.forEach(answer -> writes.add(channel.write(new TextWebSocketFrame(answer))));
            if (AI_CLOSES_AFTER_END.get()) {
                writes.add(channel.write(new CloseWebSocketFrame(1000, "AI_DONE")));
            }
            var batch = channel.newPromise();
            writes.finish(batch);
            channel.flush();
            batch.addListener(result -> {
                if (result.isSuccess()) {
                    batchWritten.tryEmitEmpty();
                    sink.success();
                } else {
                    batchWritten.tryEmitError(result.cause());
                    sink.error(result.cause());
                }
            });
        }));
    }

    @AfterAll
    static void stopAi() {
        if (ai != null) ai.disposeNow(TIMEOUT);
    }

    @BeforeEach
    void setUp() {
        AI_TEXT.clear();
        AI_AUDIO.clear();
        AI_CONNECTIONS.set(0);
        REJECT_AI.set(false);
        EXPECTED_AI_AUTH.set("Bearer " + DISPATCH_TOKEN);
        REJECTED_AI_AUTH.set(null);
        AI_AUTH_REJECTIONS.set(0);
        AI_END_REPLY.set(AI_ACK);
        AI_ANSWER_REPLIES.set(List.of(AI_ACK));
        AI_TERMINAL_BATCH_WRITTEN.set(null);
        AI_ENDS_ON_START.set(false);
        AI_CLOSES_AFTER_END.set(false);
        AI_RESUME_REPLY.set(AI_RESUMED);
        http = TestHttp.client(port, TIMEOUT);
    }

    @AfterEach
    void removeTickets() {
        if (!keys.isEmpty()) redis.delete(Flux.fromIterable(keys)).block(TIMEOUT);
        if (pausedFixtureId != null) {
            database.sql("UPDATE sessions SET status = 'ENDED' WHERE id = :id AND status = 'PAUSED'")
                    .bind("id", pausedFixtureId).fetch().rowsUpdated().block(TIMEOUT);
        }
    }

    @Nested
    @DisplayName("FE–BE–AI 중계 · 데이터 전달·티켓 재사용 차단")
    class Relay {

        @Test
        @DisplayName("AI 내부 조회는 진행 중인 회차에서 참여자의 우선순위 0이 아닌 질문만 반환한다")
        void exposesEligibleQuestionsThroughInternalApi() {
            var participants = database.sql("""
                    SELECT m.persona_id FROM projects p
                    JOIN persona_set_members m ON m.persona_set_id=p.initial_persona_set_id
                    WHERE p.id=1 ORDER BY m.display_order LIMIT 2
                    """).mapValue(Long.class).all().collectList().block(TIMEOUT);
            long selected = participants.getFirst();
            database.sql("""
                    INSERT INTO questions(persona_id, question_text, priority, metadata) VALUES
                    (:selected, '선택한 위원 질문', 2,
                        jsonb_build_object('evidence', jsonb_build_array(jsonb_build_object('page', 4)),
                                           'sourceDoc', repeat('x', 20_000))),
                    (:selected, '제외된 질문', 0, '{}'::jsonb),
                    (:other, '미참여 위원 질문', 2, '{}'::jsonb)
                    """).bind("selected", selected).bind("other", participants.getLast()).then().block(TIMEOUT);

            long sessionId = createSession(Map.of("projectId", 1, "participantPersonaIds", List.of(selected)));
            var path = "/api/internal/sessions/" + sessionId + "/questions";
            http.get().uri(path).headers(h -> h.setBearerAuth("test-ai-service"))
                    .exchange().expectStatus().isNotFound();
            var owner = ownerId();
            assertThat(sessionService.start(sessionId, owner, 0).block(TIMEOUT)).isNotNull();
            String userToken = jwtService.createAccessToken(owner, 0);
            http.get().uri(path).exchange().expectStatus().isUnauthorized();
            http.get().uri(path).headers(h -> h.setBearerAuth(userToken))
                    .exchange().expectStatus().isUnauthorized();
            http.head().uri(path).exchange().expectStatus().isUnauthorized();
            http.head().uri(path).headers(h -> h.setBearerAuth(userToken))
                    .exchange().expectStatus().isUnauthorized();
            http.head().uri(path).headers(h -> h.setBearerAuth("test-ai-service"))
                    .exchange().expectStatus().isOk().expectBody().isEmpty();
            var response = http.get().uri(path).headers(h -> h.setBearerAuth("test-ai-service"))
                    .exchange().expectStatus().isOk().expectHeader().valueEquals(HttpHeaders.CACHE_CONTROL, "no-store")
                    .expectBody().returnResult();
            var questions = mapper.readTree(response.getResponseBody()).path("data");
            assertThat(questions).hasSize(1);
            var question = questions.get(0);
            assertThat(question.path("text").asString()).isEqualTo("선택한 위원 질문");
            assertThat(question.path("personaId").asString()).isEqualTo(Long.toString(selected));
            assertThat(question.path("priority").asInt()).isEqualTo(2);
            assertThat(question.path("metadata").path("evidence").get(0).path("page").asInt()).isEqualTo(4);
            assertThat(question.path("metadata").path("sourceDoc").asString()).hasSize(20_000);
            sessionService.end(sessionId).block(TIMEOUT);
            http.get().uri(path).headers(h -> h.setBearerAuth("test-ai-service"))
                    .exchange().expectStatus().isNotFound();
        }

        @Test
        @DisplayName("텍스트와 PCM을 양방향 중계하고 같은 티켓의 재접속을 거부한다")
        void relaysFramesAndRejectsReplay() {
            long sessionId = createSession();
            String ticket = issueTicket(sessionId);
            byte[] pcm = new byte[640];
            for (int i = 0; i < pcm.length; i++) {
                pcm[i] = (byte) i;
            }
            var feText = new ConcurrentLinkedQueue<String>();
            var feAudio = new AtomicReference<byte[]>();
            var openStatus = new AtomicReference<String>();
            var headers = new HttpHeaders();
            headers.setOrigin(ORIGIN);

            new ReactorNettyWebSocketClient().execute(
                    URI.create("ws://127.0.0.1:" + port + path(sessionId, ticket)), headers,
                    socket -> Mono.when(
                            socket.send(Flux.just(socket.textMessage(FE_EVENT),
                                    socket.binaryMessage(factory -> factory.wrap(pcm)))),
                            socket.receive().take(3).doOnNext(message -> {
                                if (message.getType() == WebSocketMessage.Type.TEXT) {
                                    feText.add(message.getPayloadAsText());
                                } else {
                                    byte[] bytes = new byte[message.getPayload().readableByteCount()];
                                    message.getPayload().read(bytes);
                                    feAudio.set(bytes);
                                }
                            }).then())
                            .then(status(sessionId).doOnNext(openStatus::set))
                            .then(Mono.defer(() -> socket.close(CloseStatus.NORMAL))))
                    .block(TIMEOUT);

            assertThat(AI_TEXT).hasSize(2);
            var start = mapper.readTree(AI_TEXT.remove());
            assertThat(start.path("type").asString()).isEqualTo("session.start");
            assertThat(start.path("data").path("sessionId").asString()).isEqualTo(Long.toString(sessionId));
            assertThat(start.path("data").path("mode").asString()).isEqualTo("PRACTICE");
            assertThat(AI_TEXT).containsExactly(FE_EVENT);
            assertThat(AI_AUDIO).hasSize(1);
            assertThat(AI_AUDIO.element()).containsExactly(pcm);
            assertThat(feText).containsExactly(AI_READY, AI_ACK);
            assertThat(feAudio.get()).containsExactly(pcm);
            assertThat(openStatus.get()).isEqualTo("IN_PROGRESS");

            assertEnded(sessionId);
            assertThat(redis.hasKey(ticketKey(sessionId, ticket)).block(TIMEOUT)).isFalse();
            upgrade(sessionId, ticket, ORIGIN).expectStatus().isUnauthorized();
        }

        @Test
        @DisplayName("연습 회차 첫 프레임에는 실제로 선택한 위원만 구성 순서대로 담긴다")
        void sendsOnlySelectedPracticeParticipants() {
            var roster = roster(false);
            var selected = List.of(roster.get(1), roster.get(3));
            assertStartFrame(Map.of("projectId", 1, "mode", "PRACTICE",
                            "participantPersonaIds", selected.reversed().stream().map(RosterMember::personaId).toList()),
                    roster.getFirst().setId(), "PRACTICE", selected);
        }

        @Test
        @DisplayName("실전 회차 첫 프레임에는 해당 회차의 별도 구성과 참여 위원 전원이 담긴다")
        void sendsRealRoundWithItsSavedSet() {
            var original = roster(true);
            long setId = original.getFirst().setId();
            // ID 오름차순을 써도 통과하지 않도록 테스트 구성의 표시 순서를 뒤집는다.
            database.sql("UPDATE persona_set_members SET display_order = 100 - display_order WHERE persona_set_id = :id")
                    .bind("id", setId).fetch().rowsUpdated().block(TIMEOUT);
            assertStartFrame(Map.of("projectId", 1, "mode", "REAL", "personaSetId", setId),
                    setId, "REAL", original.reversed());
        }

        @Test
        @DisplayName("평가 전 종료 회차도 모드별 번호에 포함하고 AI와 FE 이력 번호를 일치시킨다")
        void sendsRoundNumbersMatchingProjectHistory() {
            long projectId = 2;
            long owner = ownerId(projectId);
            createSession(Map.of("projectId", projectId, "mode", "PRACTICE"), owner);
            database.sql("""
                    INSERT INTO sessions (project_id, user_id, mode, status, started_at)
                    SELECT id, user_id, 'PRACTICE', 'ENDED', now() - interval '1 day' FROM projects WHERE id=1
                    """).then().block(TIMEOUT);

            var sentRoundNumbers = new HashMap<String, Long>();
            var sentRounds = new ArrayList<Long>();
            for (String mode : List.of("PRACTICE", "REAL", "PRACTICE")) {
                long sessionId = createSession(Map.of("projectId", projectId, "mode", mode), owner);
                JsonNode data = captureStartFrame(sessionId, owner).path("data");
                assertThat(data.path("mode").asString()).isEqualTo(mode);
                assertThat(data.path("roundNo").isIntegralNumber()).isTrue();
                sentRounds.add(data.path("roundNo").asLong());
                sentRoundNumbers.put(Long.toString(sessionId), data.path("roundNo").asLong());
            }
            assertThat(sentRounds).containsExactly(1L, 1L, 2L);
            // 다음 회차가 시작될 때까지 ENDED를 유지한 뒤, 이력 조회용 평가 완료 상태로 바꾼다.
            for (String sessionId : sentRoundNumbers.keySet()) {
                assertThat(database.sql("UPDATE sessions SET status='EVALUATED' WHERE id=:id AND status='ENDED'")
                        .bind("id", Long.parseLong(sessionId)).fetch().rowsUpdated().block(TIMEOUT)).isEqualTo(1);
            }

            var result = http.get().uri("/api/project/{id}/sessions", projectId)
                    .headers(headers -> headers.setBearerAuth(jwtService.createAccessToken(owner, 0)))
                    .exchange().expectStatus().isOk().expectBody().returnResult();
            var history = mapper.readTree(result.getResponseBody()).path("data");
            var historyRoundNumbers = new HashMap<String, Long>();
            assertThat(history).hasSize(3);
            for (JsonNode row : history) {
                historyRoundNumbers.put(row.path("sessionId").asString(), row.path("roundNumber").asLong());
            }
            assertThat(historyRoundNumbers).containsExactlyInAnyOrderEntriesOf(sentRoundNumbers);
        }
    }

    @Nested
    @DisplayName("세션 시작·종료 · 동시 접속·AI 연결 실패")
    class Lifecycle {

        @Test
        @DisplayName("일시정지 후 같은 회차와 질문 체크포인트로 복원하고 최종 종료 때만 평가를 등록한다")
        void pausesResumesAndEndsSameSession() {
            long sessionId = pauseSession();
            JsonNode initial = mapper.readTree(AI_TEXT.remove()).path("data");
            var startedAt = database.sql("SELECT started_at FROM sessions WHERE id = :id")
                    .bind("id", sessionId).mapValue(java.time.OffsetDateTime.class).one().block(TIMEOUT);
            long other = createSession();
            assertThat(sessionService.start(other, ownerId(), 0).block(TIMEOUT)).isNull();

            AI_TEXT.clear();
            AI_END_REPLY.set(AI_ENDED);
            AI_CLOSES_AFTER_END.set(true);
            List<String> frames = exchangeLifecycle(sessionId, AI_RESUMED, FE_END, "IN_PROGRESS");
            assertThat(frames).containsExactly(AI_RESUMED, AI_ENDED);
            var resume = mapper.readTree(AI_TEXT.remove());
            assertThat(resume.path("type").asString()).isEqualTo("session.resume");
            var data = resume.path("data");
            assertThat(data.path("sessionId")).isEqualTo(initial.path("sessionId"));
            assertThat(data.path("roundNo")).isEqualTo(initial.path("roundNo"));
            assertThat(data.path("participantPersonaIds")).isEqualTo(initial.path("participantPersonaIds"));
            assertThat(data.path("checkpoint").path("snapshot").path("nextQuestionNo").asInt()).isEqualTo(5);
            assertThat(database.sql("SELECT started_at FROM sessions WHERE id = :id")
                    .bind("id", sessionId).mapValue(java.time.OffsetDateTime.class).one().block(TIMEOUT))
                    .isEqualTo(startedAt);
            assertThat(status(sessionId).block(TIMEOUT)).isEqualTo("EVALUATING");
            assertThat(evaluationJobCount(sessionId).block(TIMEOUT)).isEqualTo(1L);
        }

        @Test
        @DisplayName("일시정지 회차는 한 연결만 복원하고 늦은 연결은 현재 체크포인트를 바꾸지 못한다")
        void onlyOneConnectionCanClaimPausedSession() {
            long sessionId = pauseSession();
            long userId = ownerId();
            var claims = Flux.merge(sessionService.claimResume(sessionId, userId, 0),
                    sessionService.claimResume(sessionId, userId, 0)).collectList().block(TIMEOUT);
            assertThat(claims).hasSize(1);
            var first = claims.getFirst();
            database.sql("UPDATE session_checkpoints SET resume_until = now() - interval '1 second' WHERE session_id = :id")
                    .bind("id", sessionId).fetch().rowsUpdated().block(TIMEOUT);
            var second = sessionService.claimResume(sessionId, userId, 0).block(TIMEOUT);
            assertThat(second).isNotNull();
            assertThat(sessionService.confirmResume(sessionId, userId, 0, first.token()).block(TIMEOUT)).isFalse();
            sessionService.releaseResume(sessionId, userId, first.token()).block(TIMEOUT);
            assertThat(sessionService.confirmResume(sessionId, userId, 0, second.token()).block(TIMEOUT)).isTrue();
            var saved = savedCheckpoint(sessionId);
            assertThat(sessionService.saveCheckpoint(sessionId, first.token(), "{\"wrong\":true}").block(TIMEOUT)).isFalse();
            sessionService.releaseResume(sessionId, userId, first.token(),
                    new SessionDisconnectCheckpoint(1_805_000, "stale-turn")).block(TIMEOUT);
            assertThat(status(sessionId).block(TIMEOUT)).isEqualTo("IN_PROGRESS");
            assertThat(savedCheckpoint(sessionId)).isEqualTo(saved);
            sessionService.releaseResume(sessionId, userId, second.token()).block(TIMEOUT);
            assertThat(status(sessionId).block(TIMEOUT)).isEqualTo("PAUSED");
            assertThat(evaluationJobCount(sessionId).block(TIMEOUT)).isZero();
        }

        @Test
        @DisplayName("프로젝트 전환 중 시작·재개와 재개·재개 경합은 계정당 한 연결만 허용한다")
        void switchesProjectsWithoutLosingPausedRounds() {
            long a = pauseSession();
            long user = ownerId();
            long originalOwner = ownerId(2);
            database.sql("UPDATE projects SET user_id = :user WHERE id = 2")
                    .bind("user", user).fetch().rowsUpdated().block(TIMEOUT);
            try {
                long b = createSession(Map.of("projectId", 2), user);
                var pending = sessionService.claimResume(a, user, 0).block(TIMEOUT);
                authenticatedPost("/api/sessions/" + a + "/cancel", user)
                        .exchange().expectStatus().isEqualTo(409);
                assertThat(sessionService.start(b, user, 0).block(TIMEOUT)).isNull();
                assertThat(sessionService.findConnectionConflict(b, user, 0).block(TIMEOUT).reason().name())
                        .isEqualTo("OTHER_SESSION_IN_USE");
                database.sql("UPDATE session_checkpoints SET resume_until = now() - interval '1 second' WHERE session_id = :id")
                        .bind("id", a).fetch().rowsUpdated().block(TIMEOUT);
                assertThat(sessionService.findConnectionConflict(b, user, 0).block(TIMEOUT)).isNull();
                assertThat(sessionService.confirmResume(a, user, 0, pending.token()).block(TIMEOUT)).isFalse();
                var startOrResume = Mono.zip(sessionService.start(b, user, 0).hasElement(),
                        sessionService.claimResume(a, user, 0).singleOptional()).block(TIMEOUT);
                assertThat(startOrResume.getT1()).isNotEqualTo(startOrResume.getT2().isPresent());
                if (startOrResume.getT2().isPresent()) {
                    var claim = startOrResume.getT2().get();
                    assertThat(sessionService.findConnectionConflict(b, user, 0).block(TIMEOUT).sessionId())
                            .isEqualTo(Long.toString(a));
                    sessionService.releaseResume(a, user, claim.token()).block(TIMEOUT);
                    assertThat(sessionService.start(b, user, 0).block(TIMEOUT)).isNotNull();
                }
                assertThat(serverCloseStatus(a)).isEqualTo(CloseStatus.POLICY_VIOLATION.withReason("SESSION_IN_USE"));
                assertThat(sessionService.claimResume(a, user, 0).block(TIMEOUT)).isNull();
                http.get().uri("/api/sessions/{id}/connection-conflict", a)
                        .headers(headers -> headers.setBearerAuth(jwtService.createAccessToken(user, 0)))
                        .exchange().expectStatus().isOk().expectBody()
                        .jsonPath("$.data.reason").isEqualTo("OTHER_SESSION_IN_USE")
                        .jsonPath("$.data.projectId").isEqualTo("2")
                        .jsonPath("$.data.sessionId").isEqualTo(Long.toString(b));
                assertThat(sessionService.pause(b, user, 1, "{}").block(TIMEOUT)).isTrue();
                long anotherB = createSession(Map.of("projectId", 2), user);
                assertThat(sessionService.start(anotherB, user, 0).block(TIMEOUT)).isNull();
                assertThat(sessionService.findConnectionConflict(anotherB, user, 0).block(TIMEOUT).reason().name())
                        .isEqualTo("OTHER_SESSION_PAUSED");

                var claims = Flux.merge(sessionService.claimResume(a, user, 0),
                        sessionService.claimResume(b, user, 0)).collectList().block(TIMEOUT);
                assertThat(claims).hasSize(1);
                var winner = claims.getFirst();
                long claimedId = Long.parseLong(winner.session().sessionId());
                sessionService.releaseResume(claimedId, user, winner.token()).block(TIMEOUT);
                AI_END_REPLY.set(AI_ENDED);
                assertThat(exchangeLifecycle(a, AI_RESUMED, FE_END, "IN_PROGRESS"))
                        .containsExactly(AI_RESUMED, AI_ENDED);
                assertThat(evaluationJobCount(a).block(TIMEOUT)).isEqualTo(1L);
                sessionService.cancel(b, user, 0).block(TIMEOUT);
            } finally {
                database.sql("UPDATE projects SET user_id = :user WHERE id = 2")
                        .bind("user", originalOwner).fetch().rowsUpdated().block(TIMEOUT);
            }
        }

        @Test
        @DisplayName("프로젝트를 휴지통에 보내도 열린 WS가 끝날 때까지 다른 회차의 시작과 재개를 막는다")
        void deletedProjectKeepsLiveConnectionClaim() {
            long paused = pauseSession();
            long user = ownerId();
            long originalOwner = ownerId(2);
            database.sql("UPDATE projects SET user_id = :user WHERE id = 2")
                    .bind("user", user).fetch().rowsUpdated().block(TIMEOUT);
            try {
                long active = createSession(Map.of("projectId", 2), user);
                var ready = new CompletableFuture<String>();
                var socket = Mono.fromFuture(HttpClient.newHttpClient().newWebSocketBuilder().header("Origin", ORIGIN)
                        .buildAsync(URI.create("ws://127.0.0.1:" + port + path(active, issueTicket(active))),
                                new WebSocket.Listener() {
                                    @Override
                                    public CompletionStage<?> onText(WebSocket ws, CharSequence text, boolean last) {
                                        ready.complete(text.toString());
                                        ws.request(1);
                                        return null;
                                    }
                                })).block(TIMEOUT);
                long next = createSession();
                try {
                    assertThat(Mono.fromFuture(ready).block(TIMEOUT)).isEqualTo(AI_READY);
                    assertThat(projects.softDelete(user, 2).block(TIMEOUT)).isEqualTo(1L);
                    assertThat(status(active).block(TIMEOUT)).isEqualTo("IN_PROGRESS");
                    assertThat(serverCloseStatus(paused)).isEqualTo(CloseStatus.POLICY_VIOLATION.withReason("SESSION_IN_USE"));
                    sessionService.cancel(paused, user, 0).block(TIMEOUT);
                    assertThat(serverCloseStatus(next)).isEqualTo(CloseStatus.POLICY_VIOLATION.withReason("SESSION_IN_USE"));
                    var conflict = sessionService.findConnectionConflict(next, user, 0).block(TIMEOUT);
                    assertThat(conflict.reason().name()).isEqualTo("OTHER_SESSION_IN_USE");
                    assertThat(conflict.sessionId()).isEqualTo(Long.toString(active));
                } finally {
                    socket.abort();
                }
                status(active).filter(value -> !value.equals("IN_PROGRESS"))
                        .repeatWhenEmpty(retries -> retries.delayElements(Duration.ofMillis(20))).block(TIMEOUT);
                assertThat(sessionService.start(next, user, 0).block(TIMEOUT)).isNotNull();
                sessionService.end(next).block(TIMEOUT);
            } finally {
                database.sql("UPDATE projects SET deleted_at = NULL, user_id = :owner WHERE id = 2")
                        .bind("owner", originalOwner).fetch().rowsUpdated().block(TIMEOUT);
            }
        }

        @Test
        @DisplayName("활성 회차는 REST 취소를 거절하고 소유 WS 취소 확정 뒤에만 다음 회차가 시작된다")
        void cancelsOnlyThroughOwningRelay() {
            long a = createSession();
            long b = createSession();
            var ready = new CompletableFuture<String>();
            var aiClosed = new CompletableFuture<Void>();
            WATCH_AI_CLOSE.set(aiClosed);
            var browserClosed = new CompletableFuture<Integer>();
            var cancelled = new CompletableFuture<String>();
            var rowLocked = Sinks.<Void>one();
            var allowCancel = Sinks.<Void>one();
            var socket = Mono.fromFuture(HttpClient.newHttpClient().newWebSocketBuilder().header("Origin", ORIGIN)
                    .buildAsync(URI.create("ws://127.0.0.1:" + port + path(a, issueTicket(a))), new WebSocket.Listener() {
                        public CompletionStage<?> onClose(WebSocket ws, int code, String reason) {
                            browserClosed.complete(code);
                            return null;
                        }
                        public CompletionStage<?> onText(WebSocket ws, CharSequence text, boolean last) {
                            if (!ready.complete(text.toString())) cancelled.complete(text.toString());
                            ws.request(1);
                            return null;
                        }
                    })).block(TIMEOUT);
            try {
                assertThat(Mono.fromFuture(ready).block(TIMEOUT)).isEqualTo(AI_READY);
                http.post().uri("/api/sessions/{id}/cancel", a)
                        .headers(headers -> headers.setBearerAuth(jwtService.createAccessToken(ownerId(), 0)))
                        .exchange().expectStatus().isForbidden().expectBody()
                        .jsonPath("$.message").isEqualTo("CSRF 토큰이 없거나 유효하지 않습니다.");
                authenticatedPost("/api/sessions/" + a + "/cancel", ownerId())
                        .exchange().expectStatus().isEqualTo(409);
                assertThat(serverCloseStatus(b)).isEqualTo(CloseStatus.POLICY_VIOLATION.withReason("SESSION_IN_USE"));
                var unlock = TransactionalOperator.create(transactionManager).transactional(database.sql(
                                "SELECT id FROM sessions WHERE id = :id FOR UPDATE").bind("id", a)
                        .mapValue(Long.class).one().doOnNext(id -> rowLocked.tryEmitEmpty())
                        .then(allowCancel.asMono())).toFuture();
                rowLocked.asMono().block(TIMEOUT);
                socket.sendText("{\"v\":1,\"type\":\"session.cancel\",\"data\":{}}", true).join();
                Mono.fromFuture(aiClosed).block(TIMEOUT);
                socket.sendBinary(ByteBuffer.wrap(new byte[]{7}), true).join();
                socket.sendText(FE_EVENT, true).join();
                assertThat(cancelled.isDone()).isFalse();
                assertThat(status(a).block(TIMEOUT)).isEqualTo("IN_PROGRESS");
                assertThat(sessionService.findConnectionConflict(b, ownerId(), 0).block(TIMEOUT).sessionId())
                        .isEqualTo(Long.toString(a));
                allowCancel.tryEmitEmpty();
                unlock.join();
                assertThat(mapper.readTree(Mono.fromFuture(cancelled).block(TIMEOUT)).path("type").asString())
                        .isEqualTo("session.cancelled");
                assertThat(status(a).block(TIMEOUT)).isEqualTo("CANCELLED");
                assertThat(evaluationJobCount(a).block(TIMEOUT)).isZero();
                assertThat(AI_TEXT).noneMatch(frame -> frame.contains("session.cancel") || FE_EVENT.equals(frame));
                assertThat(AI_AUDIO).isEmpty();
                assertThat(Mono.fromFuture(browserClosed).block(TIMEOUT)).isEqualTo(1000);
                AI_TEXT.clear();
                assertThat(captureStartFrame(b, ownerId()).path("data").path("sessionId").asString())
                        .isEqualTo(Long.toString(b));
            } finally {
                allowCancel.tryEmitEmpty();
                socket.abort();
            }
        }

        @Test
        @DisplayName("복원 확인을 받은 소유 WS로 취소하면 체크포인트가 지워지고 평가 없이 끝난다")
        void cancelsConfirmedResume() {
            long a = pauseSession();
            String cancel = "{\"v\":1,\"type\":\"session.cancel\",\"data\":{}}";
            var frames = exchangeLifecycle(a, AI_RESUMED, cancel, "IN_PROGRESS");
            assertThat(frames).hasSize(2);
            assertThat(mapper.readTree(frames.getLast()).path("type").asString()).isEqualTo("session.cancelled");
            assertThat(status(a).block(TIMEOUT)).isEqualTo("CANCELLED");
            assertThat(database.sql("SELECT count(*) FROM session_checkpoints WHERE session_id=:id")
                    .bind("id", a).mapValue(Long.class).one().block(TIMEOUT)).isZero();
            assertThat(evaluationJobCount(a).block(TIMEOUT)).isZero();
        }

        @Test
        @DisplayName("삭제된 프로젝트는 늦은 복원 응답을 거절하고 다른 프로젝트 시작을 막지 않는다")
        void deletedPausedProjectDoesNotBlockOtherProject() {
            long sessionId = pauseSession();
            long userId = ownerId();
            long originalOwner = ownerId(2);
            var previous = sessionService.claimResume(sessionId, userId, 0).block(TIMEOUT);
            assertThat(previous).isNotNull();
            database.sql("UPDATE projects SET user_id = :userId WHERE id = 2")
                    .bind("userId", userId).fetch().rowsUpdated().block(TIMEOUT);
            try {
                long other = createSession(Map.of("projectId", 2), userId);
                database.sql("UPDATE projects SET deleted_at = now() WHERE id = 1")
                        .fetch().rowsUpdated().block(TIMEOUT);

                assertThat(sessionService.confirmResume(sessionId, userId, 0, previous.token()).block(TIMEOUT))
                        .isFalse();
                assertThat(sessionService.start(other, userId, 0).block(TIMEOUT)).isNotNull();
                database.sql("UPDATE projects SET deleted_at = NULL WHERE id = 1").fetch().rowsUpdated().block(TIMEOUT);
                assertThat(sessionService.confirmResume(sessionId, userId, 0, previous.token()).block(TIMEOUT))
                        .isFalse();
                sessionService.end(other).block(TIMEOUT);
                assertThat(status(sessionId).block(TIMEOUT)).isEqualTo("PAUSED");
            } finally {
                database.sql("UPDATE projects SET deleted_at = NULL WHERE id = 1").fetch().rowsUpdated().block(TIMEOUT);
                database.sql("UPDATE projects SET user_id = :userId WHERE id = 2")
                        .bind("userId", originalOwner).fetch().rowsUpdated().block(TIMEOUT);
            }
        }

        @Test
        @DisplayName("AI 복원 확인 전 입력을 차단하고 선점 만료 후 새 티켓으로 다시 이어 간다")
        void blocksEarlyFramesAndClosesExpiredResume() {
            long sessionId = pauseSession();
            AI_TEXT.clear();
            AI_AUDIO.clear();
            AI_RESUME_REPLY.set(AI_READY);
            var close = new CompletableFuture<CloseStatus>();
            var earlyInputSent = new AtomicBoolean();
            var socket = Mono.fromFuture(HttpClient.newHttpClient().newWebSocketBuilder().header("Origin", ORIGIN)
                    .buildAsync(URI.create("ws://127.0.0.1:" + port + path(sessionId, issueTicket(sessionId))),
                            new WebSocket.Listener() {
                                @Override
                                public CompletionStage<?> onText(WebSocket ws, CharSequence data, boolean last) {
                                    ws.request(1);
                                    if (last && AI_READY.contentEquals(data)) {
                                        return ws.sendText(FE_END, true)
                                                .thenCompose(s -> s.sendBinary(ByteBuffer.wrap(new byte[]{1, 2}), true))
                                                .thenRun(() -> earlyInputSent.set(true));
                                    }
                                    return null;
                                }

                                @Override
                                public CompletionStage<?> onClose(WebSocket ws, int code, String reason) {
                                    close.complete(CloseStatus.create(code, reason));
                                    return null;
                                }

                                @Override
                                public void onError(WebSocket ws, Throwable error) {
                                    close.completeExceptionally(error);
                                }
                            })).block(TIMEOUT);
            try {
                assertThat(Mono.fromFuture(close).block(TIMEOUT))
                        .isEqualTo(CloseStatus.POLICY_VIOLATION.withReason("RESUME_TIMEOUT"));
            } finally {
                socket.abort();
            }
            assertThat(earlyInputSent.get()).isTrue();
            assertThat(AI_TEXT).hasSize(1).noneMatch(FE_END::equals);
            assertThat(AI_AUDIO).isEmpty();
            assertThat(status(sessionId).block(TIMEOUT)).isEqualTo("PAUSED");

            AI_TEXT.clear();
            AI_RESUME_REPLY.set(AI_RESUMED);
            AI_END_REPLY.set(AI_ENDED);
            AI_CLOSES_AFTER_END.set(true);
            assertThat(exchangeLifecycle(sessionId, AI_RESUMED, FE_END, "IN_PROGRESS"))
                    .containsExactly(AI_RESUMED, AI_ENDED);
            assertThat(evaluationJobCount(sessionId).block(TIMEOUT)).isEqualTo(1);
        }

        @ParameterizedTest
        @ValueSource(booleans = {false, true})
        @DisplayName("AI 재개 응답 후 confirm 저장 전에 TCP를 끊어도 같은 체크포인트로 새 티켓 재요청이 성공한다")
        void retryAfterDisconnectDuringConfirm(boolean disconnectAi) {
            long sessionId = pauseSession();
            long userId = ownerId();
            var checkpointBefore = savedCheckpoint(sessionId);
            database.sql("""
                    CREATE OR REPLACE FUNCTION ws_confirm_gate() RETURNS trigger LANGUAGE plpgsql AS $$
                    BEGIN PERFORM pg_advisory_xact_lock(69001); RETURN NEW; END $$""")
                    .fetch().rowsUpdated().block(TIMEOUT);
            database.sql("""
                    CREATE TRIGGER ws_confirm_gate BEFORE UPDATE ON sessions FOR EACH ROW
                    WHEN (OLD.id = %d AND OLD.status = 'PAUSED' AND NEW.status = 'IN_PROGRESS')
                    EXECUTE FUNCTION ws_confirm_gate()""".formatted(sessionId)).fetch().rowsUpdated().block(TIMEOUT);
            var allowWrite = Sinks.<Void>one();
            var locked = new CompletableFuture<Void>();
            var held = org.springframework.transaction.reactive.TransactionalOperator.create(transactionManager)
                    .transactional(database.sql("SELECT pg_advisory_xact_lock(69001)").fetch().rowsUpdated()
                            .then(Mono.defer(() -> {
                                locked.complete(null);
                                return allowWrite.asMono();
                            }))).toFuture();
            Mono.fromFuture(locked).block(TIMEOUT);
            var socket = HttpClient.newHttpClient().newWebSocketBuilder().header("Origin", ORIGIN)
                    .buildAsync(URI.create("ws://127.0.0.1:" + port + path(sessionId, issueTicket(sessionId))),
                            new WebSocket.Listener() {}).join();
            java.util.UUID oldToken;
            try {
                assertThat(database.sql("""
                        SELECT EXISTS(SELECT 1 FROM pg_locks WHERE locktype = 'advisory'
                                      AND objid = 69001 AND NOT granted)""").mapValue(Boolean.class).one()
                        .filter(Boolean.TRUE::equals).repeatWhenEmpty(r -> r.delayElements(Duration.ofMillis(10)))
                        .block(TIMEOUT)).isTrue();
                oldToken = database.sql("SELECT resume_token FROM session_checkpoints WHERE session_id = :id")
                        .bind("id", sessionId).mapValue(java.util.UUID.class).one().block(TIMEOUT);
                assertThat(status(sessionId).block(TIMEOUT)).isEqualTo("PAUSED");
                if (disconnectAi) resumeAiSocket.get().disposeNow();
                else socket.abort();
            } finally {
                allowWrite.tryEmitEmpty();
                Mono.fromFuture(held).block(TIMEOUT);
                database.sql("DROP TRIGGER ws_confirm_gate ON sessions").fetch().rowsUpdated().block(TIMEOUT);
            }
            assertThat(database.sql("SELECT resume_token IS NULL FROM session_checkpoints WHERE session_id = :id")
                    .bind("id", sessionId).mapValue(Boolean.class).one().filter(Boolean.TRUE::equals)
                    .repeatWhenEmpty(retries -> retries.delayElements(Duration.ofMillis(20))).block(TIMEOUT)).isTrue();
            socket.abort();
            assertThat(savedCheckpoint(sessionId)).isEqualTo(checkpointBefore);
            assertThat(status(sessionId).block(TIMEOUT)).isEqualTo("PAUSED");
            assertThat(sessionService.confirmResume(sessionId, userId, 0, oldToken).block(TIMEOUT)).isFalse();
            AI_END_REPLY.set(AI_ENDED);
            assertThat(exchangeLifecycle(sessionId, AI_RESUMED, FE_END, "IN_PROGRESS"))
                    .containsExactly(AI_RESUMED, AI_ENDED);
            assertThat(evaluationJobCount(sessionId).block(TIMEOUT)).isEqualTo(1);
        }

        private String savedCheckpoint(long sessionId) {
            return database.sql("SELECT revision::text || ':' || snapshot::text FROM session_checkpoints WHERE session_id = :id")
                    .bind("id", sessionId).mapValue(String.class).one().block(TIMEOUT);
        }

        @Test
        @DisplayName("AI 복원 연결이 거절돼도 체크포인트를 유지하고 새 티켓으로 다시 시도할 수 있다")
        void keepsCheckpointWhenResumeConnectionFails() {
            long sessionId = pauseSession();
            long userId = ownerId();
            var saved = savedCheckpoint(sessionId);
            REJECT_AI.set(true);

            assertThat(serverCloseStatus(sessionId).getCode()).isEqualTo(1011);
            assertThat(savedCheckpoint(sessionId)).isEqualTo(saved);

            assertThat(Flux.interval(Duration.ZERO, Duration.ofMillis(25))
                    .concatMap(tick -> sessionService.claimResume(sessionId, userId, 0))
                    .next().block(TIMEOUT)).isNotNull();
            assertThat(status(sessionId).block(TIMEOUT)).isEqualTo("PAUSED");
            assertThat(evaluationJobCount(sessionId).block(TIMEOUT)).isZero();
        }

        @Test
        @DisplayName("AI가 종료 응답 직후 닫아도 FE는 평가 작업 등록 뒤 응답을 받는다")
        void forwardsEndAfterAiCloses() {
            long sessionId = createSession();
            AI_END_REPLY.set(AI_ENDED);
            AI_CLOSES_AFTER_END.set(true);

            exchangeEndFrames(sessionId, 1, 1, AI_READY, AI_ENDED, "EVALUATING", 1L);
        }

        @Test
        @DisplayName("사용자 종료 요청이 중복돼도 최종 응답과 평가 대기 작업은 한 건이다")
        void queuesOneEvaluationAfterDuplicateEnd() {
            long sessionId = createSession();
            AI_END_REPLY.set(AI_ENDED);

            exchangeEndFrames(sessionId, 2, 1, AI_READY, AI_ENDED, "EVALUATING", 1L);

            assertThat(AI_TEXT).contains(FE_END);
            var job = database.sql("""
                    SELECT j.status::text AS job_status, s.status::text AS session_status, s.ended_at IS NOT NULL AS ended
                    FROM evaluation_jobs j JOIN sessions s ON s.id = j.session_id
                    WHERE j.session_id = :sessionId
                    """).bind("sessionId", sessionId).fetch().one().block(TIMEOUT);
            assertThat(job).containsEntry("job_status", "PENDING")
                    .containsEntry("session_status", "EVALUATING").containsEntry("ended", true);
        }

        @ParameterizedTest(name = "{0}, AI 즉시 종료: {1}")
        @CsvSource({"QUESTIONS_EXHAUSTED, false", "QUESTIONS_EXHAUSTED, true", "TIME_LIMIT, false", "TIME_LIMIT, true"})
        @DisplayName("마지막 답변 후 자동 종료는 최종 이벤트와 평가 작업을 한 건만 만든다")
        void queuesOneEvaluationAfterAutomaticEnd(String reason, boolean closesAfterEnd) {
            long sessionId = createSession();
            String ended = AI_EXHAUSTED.replace("QUESTIONS_EXHAUSTED", reason);
            var handlerCompleted = Sinks.<Void>one();
            doAnswer(invocation -> ((Mono<?>) invocation.callRealMethod()).then()
                    .doOnSuccess(ignored -> handlerCompleted.tryEmitEmpty())
                    .doOnError(handlerCompleted::tryEmitError))
                    .when(webSocketHandler).handle(any(WebSocketSession.class));
            var batchWritten = Sinks.<Void>one();
            AI_TERMINAL_BATCH_WRITTEN.set(batchWritten);
            AI_CLOSES_AFTER_END.set(closesAfterEnd);
            AI_ANSWER_REPLIES.set(closesAfterEnd ? List.of(ended) : List.of(ended, ended));

            assertThat(exchangeLifecycle(sessionId, AI_READY, FE_EVENT, "IN_PROGRESS"))
                    .containsExactly(AI_READY, ended);
            batchWritten.asMono().block(TIMEOUT);
            assertThat(AI_TEXT).contains(FE_EVENT).doesNotContain(FE_END);
            // usingWhen의 비동기 정리까지 끝나야 종료 작업의 재실행 여부를 판단할 수 있다.
            handlerCompleted.asMono().block(TIMEOUT);
            verify(sessionService).endAndQueueEvaluation(sessionId);
            assertThat(evaluationJobCount(sessionId).block(TIMEOUT)).isEqualTo(1);
            http.get().uri("/api/sessions/{id}/report", sessionId)
                    .headers(headers -> headers.setBearerAuth(jwtService.createAccessToken(ownerId(), 0)))
                    .exchange().expectStatus().isOk().expectBody()
                    .jsonPath("$.data.status").isEqualTo("EVALUATING");
        }

        @ParameterizedTest(name = "{0}")
        @CsvSource({
                "직렬화 오류 한 번 뒤 복구, 40001, 1, 2, true",
                "교착 상태 한 번 뒤 복구, 40P01, 1, 2, true",
                "잠금 대기 오류 한 번 뒤 복구, 55P03, 1, 2, true",
                "연결 단절 오류 한 번 뒤 복구, 08006, 1, 2, true",
                "일시적 오류 재시도 소진, 40001, 3, 3, false",
                "영구 오류 즉시 종료, 23514, 1, 1, false"
        })
        @DisplayName("자동 종료 평가 등록은 일시적인 PostgreSQL 오류만 제한적으로 재시도한다")
        void retriesEvaluationOnlyOnTransientDatabaseErrors(String scenario, String sqlState, int failures,
                                                             long expectedAttempts, boolean succeeds) {
            long sessionId = createSession();
            AI_ANSWER_REPLIES.set(List.of(AI_EXHAUSTED));

            try {
                failEvaluationInserts(sessionId, sqlState, failures);

                var frames = exchangeLifecycle(sessionId, AI_READY, FE_EVENT, "IN_PROGRESS");
                assertThat(frames).containsExactlyElementsOf(succeeds ? List.of(AI_READY, AI_EXHAUSTED) : List.of(AI_READY));
                long attempts = database.sql("""
                        SELECT CASE WHEN is_called THEN last_value ELSE 0 END FROM ws_evaluation_attempts
                        """).mapValue(Long.class).one().block(TIMEOUT);
                assertThat(attempts).isEqualTo(expectedAttempts);
                assertThat(evaluationJobCount(sessionId).block(TIMEOUT)).isEqualTo(succeeds ? 1 : 0);
                if (succeeds) {
                    assertThat(status(sessionId).block(TIMEOUT)).isEqualTo("EVALUATING");
                } else {
                    assertEnded(sessionId);
                }
            } finally {
                database.sql("DROP TRIGGER IF EXISTS ws_fail_evaluation_insert ON evaluation_jobs").then()
                        .then(database.sql("DROP FUNCTION IF EXISTS ws_fail_evaluation_insert()").then())
                        .then(database.sql("DROP SEQUENCE IF EXISTS ws_evaluation_attempts").then())
                        .block(TIMEOUT);
            }
        }

        @ParameterizedTest(name = "완료 답변 수: {0}")
        @ValueSource(strings = {"0", "\"1\""})
        @DisplayName("완료 답변 수가 0이거나 문자열인 자동 종료는 평가를 등록하지 않는다")
        void doesNotQueueEvaluationWithoutPositiveAnswerCount(String completedTurns) {
            long sessionId = createSession();
            String ended = AI_EXHAUSTED.replace("\"completedTurns\":1", "\"completedTurns\":" + completedTurns);
            AI_ANSWER_REPLIES.set(List.of(ended));
            AI_CLOSES_AFTER_END.set(true);

            assertThat(exchangeLifecycle(sessionId, AI_READY, FE_EVENT, "IN_PROGRESS"))
                    .containsExactly(AI_READY, ended);
            assertEnded(sessionId);
            assertThat(evaluationJobCount(sessionId).block(TIMEOUT)).isZero();
        }

        @Test
        @DisplayName("답변 없이 시간 초과 시 평가 없이 회차를 종료한다")
        void endsEmptyTimeLimitWithoutEvaluation() {
            long sessionId = createSession();
            String ended = AI_EXHAUSTED.replace("QUESTIONS_EXHAUSTED", "TIME_LIMIT")
                    .replace("\"completedTurns\":1", "\"completedTurns\":0");
            AI_ANSWER_REPLIES.set(List.of(ended, ended));

            assertThat(exchangeLifecycle(sessionId, AI_READY, FE_EVENT, "IN_PROGRESS"))
                    .containsExactly(AI_READY, ended);
            assertEnded(sessionId);
            assertThat(evaluationJobCount(sessionId).block(TIMEOUT)).isZero();
        }

        @Test
        @DisplayName("일시정지 후 복원한 회차도 마지막 답변을 마치면 평가를 등록한다")
        void queuesEvaluationAfterResumedSessionExhaustsQuestions() {
            long sessionId = pauseSession();
            AI_ANSWER_REPLIES.set(List.of(AI_EXHAUSTED));

            assertThat(exchangeLifecycle(sessionId, AI_RESUMED, FE_EVENT, "IN_PROGRESS"))
                    .containsExactly(AI_RESUMED, AI_EXHAUSTED);
            assertThat(status(sessionId).block(TIMEOUT)).isEqualTo("EVALUATING");
            assertThat(evaluationJobCount(sessionId).block(TIMEOUT)).isEqualTo(1);
        }

        @Test
        @DisplayName("AI가 저장본 유실을 확정하면 회차를 닫고 평가 작업은 만들지 않는다")
        void endsOnlyOnConfirmedCheckpointLoss() {
            long sessionId = pauseSession();
            String lost = """
                    {"v":1,"type":"error","data":{"code":"CHECKPOINT_LOST","fatal":true}}""";
            AI_RESUME_REPLY.set(lost);
            assertThat(exchangeLifecycle(sessionId, lost, FE_EVENT, "ENDED")).containsExactly(lost);
            assertThat(evaluationJobCount(sessionId).block(TIMEOUT)).isZero();
        }

        @Test
        @DisplayName("AI 세션 매핑 확인 실패는 기존 체크포인트를 보존하고 재시도할 수 있다")
        void missingAiBindingKeepsCheckpoint() {
            long sessionId = pauseSession();
            String saved = savedCheckpoint(sessionId);
            AI_RESUME_REPLY.set(AI_RESUME_FAILED);
            var headers = new HttpHeaders();
            headers.setOrigin(ORIGIN);
            var frames = new ArrayList<String>();
            new ReactorNettyWebSocketClient().execute(
                    URI.create("ws://127.0.0.1:" + port + path(sessionId, issueTicket(sessionId))), headers,
                    socket -> socket.receive().map(WebSocketMessage::getPayloadAsText).doOnNext(frames::add).then())
                    .block(TIMEOUT);
            assertThat(frames).containsExactly(AI_RESUME_FAILED);
            assertThat(database.sql("SELECT resume_token IS NULL FROM session_checkpoints WHERE session_id = :id")
                    .bind("id", sessionId).mapValue(Boolean.class).one().filter(Boolean.TRUE::equals)
                    .repeatWhenEmpty(retries -> retries.delayElements(Duration.ofMillis(20))).block(TIMEOUT)).isTrue();
            assertThat(savedCheckpoint(sessionId)).isEqualTo(saved);
            assertThat(status(sessionId).block(TIMEOUT)).isEqualTo("PAUSED");
            assertThat(evaluationJobCount(sessionId).block(TIMEOUT)).isZero();
            AI_RESUME_REPLY.set(AI_RESUMED);
            AI_END_REPLY.set(AI_ENDED);
            assertThat(exchangeLifecycle(sessionId, AI_RESUMED, FE_END, "IN_PROGRESS"))
                    .containsExactly(AI_RESUMED, AI_ENDED);
        }

        @ParameterizedTest
        @ValueSource(booleans = {false, true})
        @DisplayName("종료 복구 메시지의 세션 또는 라운드가 다르면 평가하지 않고 체크포인트를 보존한다")
        void rejectsMismatchedRecoveredEnd(boolean wrongSession) {
            long sessionId = pauseSession();
            String saved = savedCheckpoint(sessionId);
            AI_RESUME_REPLY.set(AI_RECOVERED_END.replace("SESSION_ID", String.valueOf(wrongSession ? sessionId + 1 : sessionId))
                    .replace("round-2", wrongSession ? "round-1" : "other-round"));
            var frames = new ArrayList<String>();
            var headers = new HttpHeaders();
            headers.setOrigin(ORIGIN);
            new ReactorNettyWebSocketClient().execute(
                    URI.create("ws://127.0.0.1:" + port + path(sessionId, issueTicket(sessionId))), headers,
                    socket -> socket.receive().map(WebSocketMessage::getPayloadAsText).doOnNext(frames::add).then())
                    .block(TIMEOUT);
            assertThat(frames).hasSize(1);
            assertThat(mapper.readTree(frames.getFirst()).path("data").path("code").asString()).isEqualTo("RESUME_FAILED");
            assertThat(savedCheckpoint(sessionId)).isEqualTo(saved);
            assertThat(status(sessionId).block(TIMEOUT)).isEqualTo("PAUSED");
            assertThat(evaluationJobCount(sessionId).block(TIMEOUT)).isZero();
        }

        @ParameterizedTest(name = "{0}, 답변 수: {1}")
        @CsvSource({"USER, 1", "QUESTIONS_EXHAUSTED, 1", "TIME_LIMIT, 1", "TIME_LIMIT, 0"})
        @DisplayName("재개 중 유실된 종료를 복구하고 답변이 있을 때만 평가를 한 건 등록한다")
        void duplicateRecoveredEndQueuesEvaluationOnlyWithAnswers(String reason, long completedTurns) {
            long sessionId = createSession();
            pausedFixtureId = sessionId;
            AI_END_REPLY.set(null);
            AI_ANSWER_REPLIES.set(List.of("""
                    {"v":1,"type":"session.checkpoint","data":{"schemaVersion":1,"snapshot":{"currentTurnId":"turn-2","roundId":"round-2"}}}""", AI_ACK));
            var headers = new HttpHeaders();
            headers.setOrigin(ORIGIN);
            new ReactorNettyWebSocketClient().execute(
                    URI.create("ws://127.0.0.1:" + port + path(sessionId, issueTicket(sessionId))), headers,
                    socket -> socket.receive().map(WebSocketMessage::getPayloadAsText)
                            .concatMap(frame -> socket.send(Mono.just(socket.textMessage(
                                    frame.equals(AI_READY) ? FE_EVENT : FE_END)))).then())
                    .block(TIMEOUT);
            assertThat(AI_TEXT).contains(FE_END);
            assertThat(status(sessionId).filter("PAUSED"::equals)
                    .repeatWhenEmpty(retries -> retries.delayElements(Duration.ofMillis(25))).block(TIMEOUT))
                    .isEqualTo("PAUSED");
            assertThat(evaluationJobCount(sessionId).block(TIMEOUT)).isZero();
            AI_RESUME_REPLY.set(AI_RECOVERED_END.replace("SESSION_ID", String.valueOf(sessionId))
                    .replace("USER", reason).replace("\"completedTurns\":1", "\"completedTurns\":" + completedTurns));
            var frames = new java.util.ArrayList<String>();
            new ReactorNettyWebSocketClient().execute(
                    URI.create("ws://127.0.0.1:" + port + path(sessionId, issueTicket(sessionId))), headers,
                    socket -> socket.receive().map(WebSocketMessage::getPayloadAsText).doOnNext(frames::add).then())
                    .block(TIMEOUT);
            assertThat(frames).hasSize(1);
            assertThat(mapper.readTree(frames.getFirst()).path("type").asString()).isEqualTo("session.ended");
            assertThat(status(sessionId).block(TIMEOUT)).isEqualTo(completedTurns == 0 ? "ENDED" : "EVALUATING");
            assertThat(evaluationJobCount(sessionId).block(TIMEOUT)).isEqualTo(completedTurns == 0 ? 0 : 1);
        }

        @ParameterizedTest(name = "단절 전 질문 송신: {0}")
        @ValueSource(booleans = {false, true})
        @DisplayName("TCP 단절 시 체크포인트 이후 진행 시간과 질문 송신 여부를 함께 복구한다")
        void resumesCheckpointAfterTransportLoss(boolean delivered) {
            long sessionId = createSession();
            pausedFixtureId = sessionId;
            String question = "{\"v\":1,\"type\":\"question.ask\",\"data\":{\"turnId\":\"turn-1\"}}";
            AI_ANSWER_REPLIES.set(List.of("""
                    {"v":1,"type":"session.checkpoint","data":{"schemaVersion":1,"snapshot":{"currentTurnId":"turn-1","elapsedSec":1799,"activeElapsedMs":1799950}}}""",
                    delivered ? question : AI_ACK));
            var headers = new HttpHeaders();
            headers.setOrigin(ORIGIN);
            var tcp = new AtomicReference<reactor.netty.Connection>();
            var client = reactor.netty.http.client.HttpClient.create().doOnConnected(tcp::set);
            var received = new java.util.ArrayList<String>();
            new ReactorNettyWebSocketClient(client).execute(
                    URI.create("ws://127.0.0.1:" + port + path(sessionId, issueTicket(sessionId))), headers,
                    socket -> socket.send(Mono.just(socket.textMessage(FE_EVENT)))
                            .thenMany(socket.receive().map(WebSocketMessage::getPayloadAsText))
                            .concatMap(frame -> {
                                received.add(frame);
                                if (received.size() == 1) return Mono.empty();
                                assertThat(received).containsExactly(AI_READY, delivered ? question : AI_ACK);
                                return Mono.delay(Duration.ofMillis(100)).doOnNext(ignored -> tcp.get().dispose());
                            }).then()).block(TIMEOUT);
            assertThat(status(sessionId).filter("PAUSED"::equals)
                    .repeatWhenEmpty(retries -> retries.delayElements(Duration.ofMillis(25)))
                    .block(TIMEOUT)).isEqualTo("PAUSED");
            assertThat(evaluationJobCount(sessionId).block(TIMEOUT)).isZero();
            AI_TEXT.clear();
            AI_END_REPLY.set(AI_ENDED);
            assertThat(exchangeLifecycle(sessionId, AI_RESUMED, FE_END, "IN_PROGRESS"))
                    .containsExactly(AI_RESUMED, AI_ENDED);
            var data = mapper.readTree(AI_TEXT.remove()).path("data");
            assertThat(data.path("sessionId").asString()).isEqualTo(String.valueOf(sessionId));
            var snapshot = data.path("checkpoint").path("snapshot");
            assertThat(snapshot.path("currentTurnId").asString()).isEqualTo("turn-1");
            assertThat(snapshot.path("lastDeliveredTurnId").asString()).isEqualTo(delivered ? "turn-1" : "");
            assertThat(snapshot.path("activeElapsedMs").asLong()).isGreaterThanOrEqualTo(1_800_000);
            assertThat(snapshot.path("elapsedSec").asInt()).isEqualTo(1799);
        }

        @Test
        @DisplayName("종료 요청 없이 소켓만 닫으면 기존처럼 종료되고 평가 작업은 없다")
        void disconnectWithoutEndDoesNotQueueEvaluation() {
            long sessionId = createSession();

            exchangeEndFrames(sessionId, 0, 0, AI_READY, AI_ACK, "IN_PROGRESS", 0L);

            assertEnded(sessionId);
            assertThat(evaluationJobCount(sessionId).block(TIMEOUT)).isZero();
        }

        @Test
        @DisplayName("사용자 종료 요청을 보내도 AI 종료 확인 전에 끊기면 평가 작업은 없다")
        void disconnectBeforeAiConfirmsDoesNotQueueEvaluation() {
            long sessionId = createSession();

            exchangeEndFrames(sessionId, 1, 1, AI_READY, AI_ACK, "IN_PROGRESS", 0L);

            assertEnded(sessionId);
            assertThat(AI_TEXT).contains(FE_END);
            assertThat(evaluationJobCount(sessionId).block(TIMEOUT)).isZero();
        }

        @Test
        @DisplayName("AI가 USER 종료를 보내도 FE 종료 요청이 없으면 평가 작업은 없다")
        void unsolicitedAiUserEndDoesNotQueueEvaluation() {
            long sessionId = createSession();
            AI_ENDS_ON_START.set(true);

            exchangeEndFrames(sessionId, 0, 0, AI_ENDED, AI_ACK, "IN_PROGRESS", 0L);

            assertEnded(sessionId);
            assertThat(evaluationJobCount(sessionId).block(TIMEOUT)).isZero();
        }

        @Test
        @DisplayName("사용자 종료 요청 후 AI가 오류 종료를 보내면 평가 작업은 없다")
        void aiErrorEndDoesNotQueueEvaluation() {
            long sessionId = createSession();
            String errorEnded = AI_ENDED.replace("\"USER\"", "\"ERROR\"");
            AI_END_REPLY.set(errorEnded);

            exchangeEndFrames(sessionId, 1, 1, AI_READY, errorEnded, "IN_PROGRESS", 0L);

            assertEnded(sessionId);
            assertThat(evaluationJobCount(sessionId).block(TIMEOUT)).isZero();
        }

        @Test
        @DisplayName("같은 계정의 두 시작이 경합하면 하나만 시작되고 종료 후 다음 번호를 받는다")
        void concurrentStartsAssignConsecutiveRoundNumbers() {
            long lowerId = createSession();
            long higherId = createSession();
            long userId = ownerId();
            assertThat(higherId).isGreaterThan(lowerId);

            var userLocked = Sinks.<Void>one();
            var allowStart = Sinks.<Void>one();
            var startsFirst = TransactionalOperator.create(transactionManager).transactional(database
                    .sql("SELECT id FROM users WHERE id=:id FOR UPDATE").bind("id", userId)
                    .mapValue(Long.class).one()
                    .doOnNext(id -> userLocked.tryEmitEmpty())
                    .then(allowStart.asMono())
                    .then(sessionService.start(higherId, userId, 0)));
            var startsSecond = userLocked.asMono().then(sessionService.start(lowerId, userId, 0));

            // 낮은 ID의 시작도 DB 행 잠금을 실제로 기다린 다음 높은 ID 회차를 먼저 시작한다.
            var releaseAfterContention = userLocked.asMono().then(database.sql("""
                    SELECT EXISTS (SELECT 1 FROM pg_stat_activity
                        WHERE datname=current_database() AND wait_event_type='Lock'
                          AND query LIKE 'SELECT id FROM users%FOR UPDATE%')
                    """).mapValue(Boolean.class).one()
                    .filter(Boolean.TRUE::equals)
                    .repeatWhenEmpty(retries -> retries.delayElements(Duration.ofMillis(20))))
                    .doOnNext(waiting -> allowStart.tryEmitEmpty());

            var starts = Mono.zip(startsFirst, startsSecond.hasElement(), releaseAfterContention).block(TIMEOUT);
            assertThat(starts).isNotNull();
            assertThat(starts.getT1().sessionId()).isEqualTo(Long.toString(higherId));
            assertThat(starts.getT2()).isFalse();
            sessionService.end(higherId).block(TIMEOUT);
            var next = sessionService.start(lowerId, userId, 0).block(TIMEOUT);
            assertThat(next.roundNo()).isEqualTo(starts.getT1().roundNo() + 1);
            sessionService.end(lowerId).block(TIMEOUT);
        }

        @Test
        @DisplayName("두 요청이 동시에 세션을 시작하면 하나만 연결을 획득한다")
        void claimsSessionOnlyOnce() {
            long sessionId = createSession();
            long userId = ownerId();

            var claims = Flux.merge(sessionService.start(sessionId, userId, 0),
                    sessionService.start(sessionId, userId, 0)).collectList().block(TIMEOUT);

            assertThat(claims).hasSize(1);
            assertThat(claims.getFirst().sessionId()).isEqualTo(Long.toString(sessionId));
            assertThat(status(sessionId).block(TIMEOUT)).isEqualTo("IN_PROGRESS");
            sessionService.end(sessionId).block(TIMEOUT);
        }

        @Test
        @DisplayName("AI 핸드셰이크 거절 후 같은 회차의 새 티켓으로 시작한다")
        void retriesSessionWhenAiRejectsConnection() {
            REJECT_AI.set(true);
            long sessionId = createSession();

            assertThat(serverCloseStatus(sessionId)).isEqualTo(CloseStatus.SERVER_ERROR.withReason("AI_CONNECT_RETRY"));
            assertRetryable(sessionId);
            REJECT_AI.set(false);
            assertThat(captureStartFrame(sessionId, ownerId()).path("type").asString()).isEqualTo("session.start");
        }

        @Test
        @DisplayName("AI가 전송 토큰을 거절하면 시작 프레임 없이 READY를 복원한다")
        void rejectsAnIncorrectAiDispatchToken() {
            EXPECTED_AI_AUTH.set("Bearer different-test-token");
            long sessionId = createSession();

            assertThat(serverCloseStatus(sessionId)).isEqualTo(CloseStatus.SERVER_ERROR.withReason("AI_CONNECT_RETRY"));
            assertThat(AI_AUTH_REJECTIONS.get()).isEqualTo(1);
            assertThat(REJECTED_AI_AUTH.get()).isEqualTo("Bearer " + DISPATCH_TOKEN);
            assertThat(AI_CONNECTIONS.get()).isZero();
            assertThat(AI_TEXT).isEmpty();
            assertRetryable(sessionId);
        }

        @Test
        @DisplayName("전송 토큰이 없으면 빈 Bearer 헤더를 보내지 않고 READY를 복원한다")
        void rejectsAnAbsentAiDispatchToken() {
            long sessionId = createSession();
            var browser = mock(WebSocketSession.class);
            var handshake = mock(HandshakeInfo.class);
            var principal = UsernamePasswordAuthenticationToken.authenticated(
                    new SessionPrincipal(sessionId, ownerId(), 0), null, List.of());
            CloseStatus expectedClose = CloseStatus.SERVER_ERROR.withReason("AI_CONNECT_RETRY");
            when(browser.getHandshakeInfo()).thenReturn(handshake);
            when(handshake.getPrincipal()).thenReturn(Mono.just(principal));
            when(browser.receive()).thenReturn(Flux.never());
            when(browser.isOpen()).thenReturn(true);
            when(browser.close(expectedClose)).thenReturn(Mono.empty());
            var handler = new SessionWebSocketHandler(sessionService, mapper,
                    URI.create("ws://127.0.0.1:" + ai.port() + AI_PATH), "");

            handler.handle(browser).block(TIMEOUT);

            verify(browser).close(expectedClose);
            assertThat(AI_AUTH_REJECTIONS.get()).isEqualTo(1);
            assertThat(REJECTED_AI_AUTH.get()).isNull();
            assertThat(AI_CONNECTIONS.get()).isZero();
            assertThat(AI_TEXT).isEmpty();
            assertRetryable(sessionId);
        }

        @Test
        @DisplayName("AI TCP 접속 거절은 같은 회차를 READY로 되돌린다")
        void retriesAfterTcpRefusal() throws Exception {
            long sessionId = createSession();
            int closedPort;
            try (var reserved = new java.net.ServerSocket(0, 1, java.net.InetAddress.getLoopbackAddress())) {
                closedPort = reserved.getLocalPort();
            }
            var browser = mock(WebSocketSession.class);
            var handshake = mock(HandshakeInfo.class);
            var principal = UsernamePasswordAuthenticationToken.authenticated(
                    new SessionPrincipal(sessionId, ownerId(), 0), null, List.of());
            var retry = CloseStatus.SERVER_ERROR.withReason("AI_CONNECT_RETRY");
            when(browser.getHandshakeInfo()).thenReturn(handshake);
            when(handshake.getPrincipal()).thenReturn(Mono.just(principal));
            when(browser.receive()).thenReturn(Flux.never());
            when(browser.isOpen()).thenReturn(true);
            when(browser.close(retry)).thenReturn(Mono.empty());
            new SessionWebSocketHandler(sessionService, mapper, URI.create("ws://127.0.0.1:" + closedPort + AI_PATH),
                    DISPATCH_TOKEN).handle(browser).block(TIMEOUT);
            verify(browser).close(retry);
            assertRetryable(sessionId);
        }

        @Test
        @DisplayName("AI가 HTTP 업그레이드에 응답하지 않아도 기한 내 같은 ID를 재시도할 수 있다")
        void boundsStalledInitialUpgrade() {
            long sessionId = createSession();
            HOLD_UPGRADE.set(true);
            try {
                assertThat(serverCloseStatus(sessionId)).isEqualTo(CloseStatus.SERVER_ERROR.withReason("AI_CONNECT_RETRY"));
                assertThat(AI_TEXT).isEmpty();
                assertRetryable(sessionId);
            } finally {
                HOLD_UPGRADE.set(false);
            }
            assertThat(captureStartFrame(sessionId, ownerId()).path("data").path("sessionId").asString())
                    .isEqualTo(Long.toString(sessionId));
        }

        private void assertRetryable(long sessionId) {
            assertThat(status(sessionId).block(TIMEOUT)).isEqualTo("READY");
            assertThat(database.sql("SELECT started_at IS NULL FROM sessions WHERE id = :id")
                    .bind("id", sessionId).mapValue(Boolean.class).one().block(TIMEOUT)).isTrue();
        }

        private CloseStatus serverCloseStatus(long sessionId) {
            String ticket = issueTicket(sessionId);
            var headers = new HttpHeaders();
            headers.setOrigin(ORIGIN);
            var close = new AtomicReference<CloseStatus>();

            new ReactorNettyWebSocketClient().execute(
                    URI.create("ws://127.0.0.1:" + port + path(sessionId, ticket)), headers,
                    socket -> socket.receive().then(socket.closeStatus()).doOnNext(close::set).then())
                    .block(TIMEOUT);

            return close.get();
        }

        @Test
        @DisplayName("티켓 승인 후 DB 시작이 거절되면 AI 소켓을 열지 않는다")
        void doesNotConnectToAiWhenDatabaseRejectsStart() {
            long sessionId = createSession();
            String ticket = issueTicket(sessionId);
            var browserOpened = Sinks.<Void>one();
            var headers = new HttpHeaders();
            headers.setOrigin(ORIGIN);
            long userId = ownerId();
            var client = new ReactorNettyWebSocketClient();
            var observedClose = new AtomicReference<CloseStatus>();
            Mono<Void> browser = client.execute(URI.create("ws://127.0.0.1:" + port + path(sessionId, ticket)),
                    headers, socket -> {
                        browserOpened.tryEmitEmpty();
                        return socket.receive().then(socket.closeStatus()).doOnNext(observedClose::set).then();
                    });
            // 티켓 검증은 정상 완료시키고, 시작이 사용하는 사용자 잠금만 잡아 DB 거절을 재현한다.
            var userLocked = Sinks.<Void>one();
            var rejectStart = TransactionalOperator.create(transactionManager).transactional(database
                    .sql("SELECT id FROM users WHERE id = :userId FOR UPDATE").bind("userId", userId)
                    .mapValue(Long.class).one()
                    .doOnNext(id -> userLocked.tryEmitEmpty())
                    .then(browserOpened.asMono())
                    .then(database.sql("UPDATE sessions SET status = 'ENDED' WHERE id = :sessionId")
                            .bind("sessionId", sessionId).fetch().rowsUpdated()).then());

            Mono.when(rejectStart, userLocked.asMono().then(browser)).block(TIMEOUT);
            assertThat(observedClose.get()).isEqualTo(CloseStatus.POLICY_VIOLATION.withReason("SESSION_IN_USE"));
            assertThat(AI_CONNECTIONS.get()).isZero();
            assertThat(AI_TEXT).isEmpty();
            assertThat(status(sessionId).block(TIMEOUT)).isEqualTo("ENDED");
        }
    }

    @Nested
    @DisplayName("접속 검증 · 티켓·Origin·업그레이드")
    class Handshake {

        @Test
        @DisplayName("다른 세션의 티켓을 거부하고 원래 티켓은 유지한다")
        void rejectsTicketForAnotherSession() {
            long sessionId = createSession();
            String ticket = issueTicket(sessionId);
            upgrade(createSession(), ticket, ORIGIN).expectStatus().isUnauthorized();
            assertThat(redis.hasKey(ticketKey(sessionId, ticket)).block(TIMEOUT)).isTrue();
        }

        @Test
        @DisplayName("허용하지 않은 Origin과 일반 GET은 티켓을 소비하지 않는다")
        void validatesUpgradeAndOriginBeforeConsumingTicket() {
            long sessionId = createSession();
            String ticket = issueTicket(sessionId);
            http.get().uri(path(sessionId, ticket)).exchange().expectStatus().isBadRequest();
            upgrade(sessionId, ticket, "http://example.invalid").expectStatus().isForbidden();
            assertThat(redis.hasKey(ticketKey(sessionId, ticket)).block(TIMEOUT)).isTrue();
        }

        @Test
        @DisplayName("만료된 티켓은 업그레이드 전에 거부한다")
        void rejectsExpiredTicket() {
            long sessionId = createSession();
            String ticket = issueTicket(sessionId);
            redis.expire(ticketKey(sessionId, ticket), Duration.ofMillis(1))
                    .then(Mono.delay(Duration.ofMillis(25))).block(TIMEOUT);

            upgrade(sessionId, ticket, ORIGIN).expectStatus().isUnauthorized();
            assertThat(status(sessionId).block(TIMEOUT)).isEqualTo("READY");
        }

        @Test
        @DisplayName("티켓 발급 후에 세션이 종료됐으면 접속을 거부한다")
        void checksSessionStatusAgainAtUpgrade() {
            long sessionId = createSession();
            String ticket = issueTicket(sessionId);
            database.sql("UPDATE sessions SET status = 'ENDED' WHERE id = :sessionId")
                    .bind("sessionId", sessionId).fetch().rowsUpdated().block(TIMEOUT);

            upgrade(sessionId, ticket, ORIGIN).expectStatus().isUnauthorized();
            assertThat(redis.hasKey(ticketKey(sessionId, ticket)).block(TIMEOUT)).isFalse();
        }
    }

    private long pauseSession() {
        long sessionId = createSession();
        pausedFixtureId = sessionId;
        List<String> frames = exchangeLifecycle(sessionId, AI_READY, FE_PAUSE, "IN_PROGRESS");
        assertThat(frames).hasSize(2);
        var paused = mapper.readTree(frames.getLast());
        assertThat(paused.path("type").asString()).isEqualTo("session.paused");
        assertThat(paused.path("data").path("checkpoint").isMissingNode()).isTrue();
        assertThat(status(sessionId).block(TIMEOUT)).isEqualTo("PAUSED");
        assertThat(evaluationJobCount(sessionId).block(TIMEOUT)).isZero();
        assertThat(database.sql("SELECT snapshot->>'nextQuestionNo' FROM session_checkpoints WHERE session_id = :id")
                .bind("id", sessionId).mapValue(String.class).one().block(TIMEOUT)).isEqualTo("5");
        return sessionId;
    }

    private List<String> exchangeLifecycle(long sessionId, String firstFrame, String request, String expectedStatus) {
        var headers = new HttpHeaders();
        headers.setOrigin(ORIGIN);
        var replies = new AtomicReference<List<String>>();
        new ReactorNettyWebSocketClient().execute(
                URI.create("ws://127.0.0.1:" + port + path(sessionId, issueTicket(sessionId))), headers,
                socket -> socket.receive().map(WebSocketMessage::getPayloadAsText)
                        .switchOnFirst((signal, frames) -> {
                            assertThat(signal.get()).isEqualTo(firstFrame);
                            return status(sessionId).doOnNext(current -> assertThat(current).isEqualTo(expectedStatus))
                                    .then(socket.send(Mono.fromSupplier(() -> socket.textMessage(request))))
                                    .then(frames.collectList());
                        }).single().doOnNext(replies::set).then()).block(TIMEOUT);
        return replies.get();
    }

    private void exchangeEndFrames(long sessionId, int endRequests, int endReplies, String firstFrame, String endReply,
                                   String expectedStatus, long expectedJobs) {
        String ticket = issueTicket(sessionId);
        var headers = new HttpHeaders();
        headers.setOrigin(ORIGIN);
        new ReactorNettyWebSocketClient().execute(URI.create("ws://127.0.0.1:" + port + path(sessionId, ticket)),
                headers, socket -> socket.receive().map(WebSocketMessage::getPayloadAsText)
                        .switchOnFirst((signal, frames) -> {
                            assertThat(signal.get()).isEqualTo(firstFrame);
                            return socket.send(Flux.range(0, endRequests).map(index -> socket.textMessage(FE_END)))
                                    .then(frames.take(endReplies + 1L).collectList());
                        })
                        .single()
                        .doOnNext(frames -> {
                            assertThat(frames).hasSize(endReplies + 1).startsWith(firstFrame);
                            assertThat(frames.subList(1, frames.size())).allMatch(endReply::equals);
                        })
                        .then(status(sessionId).doOnNext(value -> assertThat(value).isEqualTo(expectedStatus)))
                        .then(evaluationJobCount(sessionId).doOnNext(count -> assertThat(count).isEqualTo(expectedJobs)))
                        .then(Mono.defer(() -> socket.close(CloseStatus.NORMAL))))
                .block(TIMEOUT);
    }

    private Mono<Long> evaluationJobCount(long sessionId) {
        return database.sql("SELECT count(*) FROM evaluation_jobs WHERE session_id = :sessionId")
                .bind("sessionId", sessionId).mapValue(Long.class).one();
    }

    private void failEvaluationInserts(long sessionId, String sqlState, int failures) {
        // PostgreSQL 시퀀스는 INSERT가 롤백돼도 시도 횟수를 보존한다.
        database.sql("CREATE SEQUENCE ws_evaluation_attempts").then()
                .then(database.sql("""
                        CREATE FUNCTION ws_fail_evaluation_insert() RETURNS trigger LANGUAGE plpgsql AS $test$
                        BEGIN
                            IF NEW.session_id = %d AND nextval('ws_evaluation_attempts') <= %d THEN
                                RAISE EXCEPTION USING ERRCODE = '%s', MESSAGE = '평가 등록 테스트 오류';
                            END IF;
                            RETURN NEW;
                        END;
                        $test$
                        """.formatted(sessionId, failures, sqlState)).then())
                .then(database.sql("""
                        CREATE TRIGGER ws_fail_evaluation_insert BEFORE INSERT ON evaluation_jobs
                        FOR EACH ROW EXECUTE FUNCTION ws_fail_evaluation_insert()
                        """).then())
                .block(TIMEOUT);
    }

    private long createSession() {
        return createSession(Map.of("projectId", 1));
    }

    private record RosterMember(long setId, long personaId) {}

    private List<RosterMember> roster(boolean useAlternateSet) {
        return database.sql("""
                SELECT m.persona_set_id, m.persona_id FROM projects p
                JOIN persona_sets s ON s.project_id = p.id
                JOIN persona_set_members m ON m.persona_set_id = s.persona_set_id
                WHERE p.id = 1 AND (s.persona_set_id <> p.initial_persona_set_id) = :alternate
                ORDER BY m.display_order
                """).bind("alternate", useAlternateSet)
                .map((row, metadata) -> new RosterMember(row.get("persona_set_id", Long.class),
                        row.get("persona_id", Long.class))).all().collectList().block(TIMEOUT);
    }

    private void assertStartFrame(Map<String, ?> request, long setId, String mode, List<RosterMember> roster) {
        long sessionId = createSession(request);
        JsonNode captured = captureStartFrame(sessionId, ownerId());
        var roundNo = captured.path("data").path("roundNo");
        assertThat(roundNo.isIntegralNumber()).isTrue();
        assertThat(roundNo.asLong()).isPositive();
        assertThat(captured).isEqualTo(mapper.valueToTree(Map.of(
                "v", 1, "type", "session.start", "data", Map.of(
                        "sessionId", Long.toString(sessionId), "projectId", "1", "mode", mode,
                        "roundNo", roundNo, "personaSetId", Long.toString(setId), "participantPersonaIds",
                        roster.stream().map(member -> Long.toString(member.personaId())).toList()))));
        System.out.println("모의 AI 첫 수신 " + mode + " " + captured);
    }

    private JsonNode captureStartFrame(long sessionId, long userId) {
        String ticket = issueTicket(sessionId, userId);
        int previousConnections = AI_CONNECTIONS.get();
        var headers = new HttpHeaders();
        headers.setOrigin(ORIGIN);
        new ReactorNettyWebSocketClient().execute(URI.create("ws://127.0.0.1:" + port + path(sessionId, ticket)),
                headers, socket -> socket.receive().next()
                        .doOnNext(frame -> assertThat(frame.getPayloadAsText()).isEqualTo(AI_READY))
                        .then(status(sessionId).doOnNext(value -> assertThat(value).isEqualTo("IN_PROGRESS")))
                        .then(Mono.defer(() -> socket.close(CloseStatus.NORMAL))))
                .block(TIMEOUT);

        assertThat(AI_CONNECTIONS.get()).isEqualTo(previousConnections + 1);
        assertThat(AI_TEXT).hasSize(1);
        JsonNode captured = mapper.readTree(AI_TEXT.remove());
        assertEnded(sessionId);
        return captured;
    }

    private long createSession(Map<String, ?> request) {
        return createSession(request, ownerId());
    }

    private long createSession(Map<String, ?> request, long userId) {
        var response = authenticatedPost("/api/sessions", userId)
                .contentType(MediaType.APPLICATION_JSON).bodyValue(request)
                .exchange().expectStatus().isCreated().expectBody().returnResult();
        return Long.parseLong(mapper.readTree(response.getResponseBody()).path("data")
                .path("sessionId").asString());
    }

    private Mono<String> status(long sessionId) {
        return database.sql("SELECT status::text FROM sessions WHERE id = :sessionId")
                .bind("sessionId", sessionId).mapValue(String.class).one();
    }

    private String issueTicket(long sessionId) {
        return issueTicket(sessionId, ownerId());
    }

    private String issueTicket(long sessionId, long userId) {
        var response = authenticatedPost(PATH + sessionId + "/ticket", userId)
                .exchange().expectStatus().isOk().expectBody().returnResult();
        String ticket = mapper.readTree(response.getResponseBody()).path("data").path("ticket").asString();
        keys.add(ticketKey(sessionId, ticket));
        return ticket;
    }

    private long ownerId() {
        return ownerId(1);
    }

    private long ownerId(long projectId) {
        return database.sql("SELECT user_id FROM projects WHERE id = :id")
                .bind("id", projectId).mapValue(Long.class).one().block(TIMEOUT);
    }

    private WebTestClient.RequestBodySpec authenticatedPost(String path, long userId) {
        var csrf = http.get().uri("/api/user/csrf").exchange()
                .expectStatus().isOk().expectBody().returnResult();
        var csrfData = mapper.readTree(csrf.getResponseBody()).path("data");
        String accessToken = jwtService.createAccessToken(userId, 0);
        return http.post().uri(path)
                .cookie("XSRF-TOKEN", csrf.getResponseCookies().getFirst("XSRF-TOKEN").getValue())
                .header(csrfData.path("headerName").asString(), csrfData.path("token").asString())
                .headers(headers -> headers.setBearerAuth(accessToken));
    }

    private void assertEnded(long sessionId) {
        assertThat(status(sessionId).filter("ENDED"::equals)
                .repeatWhenEmpty(retries -> retries.delayElements(Duration.ofMillis(25)))
                .block(TIMEOUT)).isEqualTo("ENDED");
    }

    private WebTestClient.ResponseSpec upgrade(long sessionId, String ticket, String origin) {
        return http.get().uri(path(sessionId, ticket))
                .header(HttpHeaders.UPGRADE, "websocket")
                .header(HttpHeaders.ORIGIN, origin)
                .exchange();
    }

    private static String path(long sessionId, String ticket) {
        return PATH + sessionId + "?ticket=" + ticket;
    }

    private static String ticketKey(long sessionId, String ticket) {
        return "ptssam:session:" + sessionId + ":ticket:" + ticket;
    }
}
