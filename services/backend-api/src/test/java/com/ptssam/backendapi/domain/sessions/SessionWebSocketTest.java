package com.ptssam.backendapi.domain.sessions;

import com.ptssam.backendapi.support.TestHttp;
import com.ptssam.backendapi.domain.sessions.service.SessionService;
import com.ptssam.backendapi.domain.sessions.websocket.SessionWebSocketHandler;
import com.ptssam.backendapi.domain.sessions.websocket.SessionWebSocketHandler.SessionPrincipal;
import com.ptssam.backendapi.global.security.JwtService;
import io.netty.buffer.ByteBufUtil;
import io.netty.buffer.Unpooled;
import io.netty.handler.codec.http.websocketx.BinaryWebSocketFrame;
import io.netty.handler.codec.http.websocketx.TextWebSocketFrame;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Nested;
import org.junit.jupiter.api.Test;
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
import reactor.netty.http.server.HttpServer;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.ObjectMapper;

import java.net.URI;
import java.time.Duration;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Queue;
import java.util.concurrent.ConcurrentLinkedQueue;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT, properties = {
        "spring.sql.init.data-locations=classpath:db/local/session-seed.sql,classpath:fixtures/session-personas.sql",
        "app.document-jobs.callback-token=test-ai-service"
})
@ActiveProfiles({"local", "test"})
@TestPropertySource("classpath:application-test.properties")
@DisplayName("[API] 세션 웹소켓 · 접속 인증·AI 중계")
class SessionWebSocketTest {

    private static final Duration TIMEOUT = Duration.ofSeconds(10);
    private static final String ORIGIN = "http://localhost:5173";
    private static final String PATH = "/api/ws/sessions/";
    private static final String AI_PATH = "/internal/ws/sessions";
    private static final String DISPATCH_TOKEN = "test-ai-dispatch";
    private static final String FE_EVENT = "{\"v\":1,\"type\":\"answer.finish\",\"data\":{}}";
    private static final String AI_READY = "{\"v\":1,\"type\":\"stream.ready\",\"data\":{}}";
    private static final String AI_ACK = "{\"v\":1,\"type\":\"answer.ack\",\"data\":{}}";
    private static final Queue<String> AI_TEXT = new ConcurrentLinkedQueue<>();
    private static final Queue<byte[]> AI_AUDIO = new ConcurrentLinkedQueue<>();
    private static final AtomicInteger AI_CONNECTIONS = new AtomicInteger();
    private static final AtomicBoolean REJECT_AI = new AtomicBoolean();
    private static final AtomicReference<String> EXPECTED_AI_AUTH = new AtomicReference<>();
    private static final AtomicReference<String> REJECTED_AI_AUTH = new AtomicReference<>();
    private static final AtomicInteger AI_AUTH_REJECTIONS = new AtomicInteger();
    private static DisposableServer ai;

    @Autowired DatabaseClient database;
    @Autowired ReactiveStringRedisTemplate redis;
    @Autowired JwtService jwtService;
    @Autowired SessionService sessionService;
    @Autowired ObjectMapper mapper;
    @Autowired ReactiveTransactionManager transactionManager;
    @LocalServerPort int port;

    private final List<String> keys = new ArrayList<>();
    private WebTestClient http;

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
                        .route(request -> REJECT_AI.get() && AI_PATH.equals(request.uri()),
                                (request, response) -> response.status(503).send())
                        .ws(AI_PATH, (in, out) -> {
                            AI_CONNECTIONS.incrementAndGet();
                            return out.sendObject(in.receiveFrames().handle((frame, sink) -> {
                                    if (frame instanceof TextWebSocketFrame text) {
                                        AI_TEXT.add(text.text());
                                        sink.next(new TextWebSocketFrame(AI_TEXT.size() == 1 ? AI_READY : AI_ACK));
                                    } else if (frame instanceof BinaryWebSocketFrame binary) {
                                        byte[] pcm = ByteBufUtil.getBytes(binary.content());
                                        AI_AUDIO.add(pcm);
                                        sink.next(new BinaryWebSocketFrame(Unpooled.wrappedBuffer(pcm)));
                                    }
                            }));
                        }))
                .bindNow(TIMEOUT);
        registry.add("app.ws.ai-url", () -> "ws://127.0.0.1:" + ai.port() + AI_PATH);
        registry.add("app.ws.allowed-origin", () -> ORIGIN);
        registry.add("app.document-jobs.dispatch.token", () -> DISPATCH_TOKEN);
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
        http = TestHttp.client(port, TIMEOUT);
    }

    @AfterEach
    void removeTickets() {
        if (!keys.isEmpty()) redis.delete(Flux.fromIterable(keys)).block(TIMEOUT);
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
        @DisplayName("같은 모드의 두 시작이 경합하면 세션 ID 순서와 무관하게 번호가 겹치지 않는다")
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

            var starts = Mono.zip(startsFirst, startsSecond, releaseAfterContention).block(TIMEOUT);
            assertThat(starts).isNotNull();
            assertThat(starts.getT1().sessionId()).isEqualTo(Long.toString(higherId));
            assertThat(starts.getT2().sessionId()).isEqualTo(Long.toString(lowerId));
            assertThat(starts.getT2().roundNo()).isEqualTo(starts.getT1().roundNo() + 1);
            Mono.when(sessionService.end(higherId), sessionService.end(lowerId)).block(TIMEOUT);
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
        @DisplayName("AI가 연결을 거절하면 FE에 1011을 보내고 세션을 종료한다")
        void endsSessionWhenAiRejectsConnection() {
            REJECT_AI.set(true);
            long sessionId = createSession();

            assertThat(serverCloseStatus(sessionId)).isEqualTo(CloseStatus.SERVER_ERROR.withReason("STREAM_FAILED"));
            assertEnded(sessionId);
        }

        @Test
        @DisplayName("AI가 잘못된 전송 토큰을 거절하면 시작 프레임 없이 중계와 회차를 종료한다")
        void rejectsAnIncorrectAiDispatchToken() {
            EXPECTED_AI_AUTH.set("Bearer different-test-token");
            long sessionId = createSession();

            assertThat(serverCloseStatus(sessionId)).isEqualTo(CloseStatus.SERVER_ERROR.withReason("STREAM_FAILED"));
            assertThat(AI_AUTH_REJECTIONS.get()).isEqualTo(1);
            assertThat(REJECTED_AI_AUTH.get()).isEqualTo("Bearer " + DISPATCH_TOKEN);
            assertThat(AI_CONNECTIONS.get()).isZero();
            assertThat(AI_TEXT).isEmpty();
            assertEnded(sessionId);
        }

        @Test
        @DisplayName("전송 토큰이 없으면 빈 Bearer 헤더를 보내지 않고 AI 인증 거절 시 회차를 종료한다")
        void rejectsAnAbsentAiDispatchToken() {
            long sessionId = createSession();
            var browser = mock(WebSocketSession.class);
            var handshake = mock(HandshakeInfo.class);
            var principal = UsernamePasswordAuthenticationToken.authenticated(
                    new SessionPrincipal(sessionId, ownerId(), 0), null, List.of());
            CloseStatus expectedClose = CloseStatus.SERVER_ERROR.withReason("STREAM_FAILED");
            when(browser.getHandshakeInfo()).thenReturn(handshake);
            when(handshake.getPrincipal()).thenReturn(Mono.just(principal));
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
            assertEnded(sessionId);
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
        assertThat(Flux.interval(Duration.ZERO, Duration.ofMillis(25))
                .concatMap(tick -> status(sessionId)).filter("ENDED"::equals)
                .next().block(TIMEOUT)).isEqualTo("ENDED");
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
