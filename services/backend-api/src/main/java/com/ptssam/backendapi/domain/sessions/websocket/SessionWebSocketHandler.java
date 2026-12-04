package com.ptssam.backendapi.domain.sessions.websocket;

import com.ptssam.backendapi.domain.sessions.dto.SessionConnectionData;
import com.ptssam.backendapi.domain.sessions.dto.SessionDisconnectCheckpoint;
import com.ptssam.backendapi.domain.sessions.service.SessionService;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.core.io.buffer.DefaultDataBufferFactory;
import org.springframework.http.HttpHeaders;
import org.springframework.security.core.Authentication;
import org.springframework.stereotype.Component;
import org.springframework.util.StringUtils;
import org.springframework.web.reactive.socket.CloseStatus;
import org.springframework.web.reactive.socket.WebSocketHandler;
import org.springframework.web.reactive.socket.WebSocketMessage;
import org.springframework.web.reactive.socket.WebSocketSession;
import org.springframework.web.reactive.socket.client.ReactorNettyWebSocketClient;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Sinks;
import reactor.netty.channel.AbortedException;
import tools.jackson.core.JacksonException;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.ObjectMapper;
import tools.jackson.databind.node.ObjectNode;

import java.net.URI;
import java.time.Duration;
import java.time.Instant;
import java.util.Map;
import java.util.Optional;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicReference;

@Slf4j
@Component
public class SessionWebSocketHandler implements WebSocketHandler {

    private final SessionService sessionService;
    private final ObjectMapper objectMapper;
    private final URI aiUrl;
    private final String aiDispatchToken;
    @Value("${app.ws.ai-connect-timeout:5s}")
    private Duration aiConnectTimeout = Duration.ofSeconds(5);

    private enum Upgrade { WAITING, CONNECTED, EXPIRED }

    private final ReactorNettyWebSocketClient aiClient = new ReactorNettyWebSocketClient();

    public SessionWebSocketHandler(
            SessionService sessionService,
            ObjectMapper objectMapper,
            @Value("${app.ws.ai-url}") URI aiUrl,
            @Value("${app.document-jobs.dispatch.token}") String aiDispatchToken
    ) {
        this.sessionService = sessionService;
        this.objectMapper = objectMapper;
        this.aiUrl = aiUrl;
        this.aiDispatchToken = aiDispatchToken;
    }

    // FE ↔ BE 웹소켓이 열리면 티켓 인증에서 만든 세션·회원 정보를 꺼내 중계를 시작한다.
    // 중계 중 오류가 전파되면 FE ↔ BE 웹소켓을 1011로 닫는다.
    @Override
    public Mono<Void> handle(WebSocketSession browser) {
        return browser.getHandshakeInfo().getPrincipal()
                .ofType(Authentication.class)
                .map(Authentication::getPrincipal)
                .ofType(SessionPrincipal.class)
                .switchIfEmpty(Mono.error(new IllegalStateException("세션 인증 정보 없음")))
                .flatMap(principal -> relaySession(browser, principal))
                .onErrorResume(error -> {
                    if (error instanceof InitialConnectFailure) return closeIfOpen(browser, CloseStatus.SERVER_ERROR.withReason("AI_CONNECT_RETRY"));
                    if (error instanceof ResponseStatusException response
                            && SessionService.FIELD_DATA_CHANGED.equals(response.getReason())) {
                        return closeIfOpen(browser, CloseStatus.POLICY_VIOLATION.withReason(SessionService.FIELD_DATA_CHANGED));
                    }
                    // 예외 메시지나 접속 URL에 티켓이 들어갈 수 있어 예외 타입만 기록함
                    log.warn("세션 WebSocket 중계 실패 ({})", error.getClass().getSimpleName());
                    return closeIfOpen(browser, CloseStatus.SERVER_ERROR.withReason("STREAM_FAILED"));
                });
    }

    // DB에서 세션을 시작한 뒤 BE ↔ AI 웹소켓을 열어 FE ↔ AI 메시지를 중계한다.
    // AI 연결이 실패하거나 중계가 끝나면 FE ↔ BE 웹소켓도 닫는다.
    private static final class InitialConnectFailure extends RuntimeException {}

    private Mono<Void> relaySession(WebSocketSession browser, SessionPrincipal principal) {
        long sessionId = principal.sessionId();
        var terminalEvent = new AtomicReference<Mono<String>>();
        var resumeConfirmation = new AtomicReference<Mono<Void>>();
        var activeClock = new SessionActiveClock();
        // 시작 결과를 공유해 소켓이 커밋을 기다리다 끊겨도 실제로 시작된 세션을 종료한다.
        return Mono.usingWhen(
                Mono.fromSupplier(() -> sessionService.start(
                        sessionId, principal.userId(), principal.authVersion())
                        .map(started -> new SessionConnectionData(started, null))
                        .switchIfEmpty(Mono.defer(() -> sessionService.claimResume(
                                        sessionId, principal.userId(), principal.authVersion())
                                .map(resume -> new SessionConnectionData(resume.session(), resume))))
                        .map(Optional::of).defaultIfEmpty(Optional.empty()).cache()),
                start -> start.flatMap(started -> started.isPresent()
                        ? connectToAi(browser, principal, started.orElseThrow(), terminalEvent, resumeConfirmation, activeClock)
                        : closeIfOpen(browser, CloseStatus.POLICY_VIOLATION.withReason("SESSION_IN_USE"))),
                start -> start.onErrorReturn(Optional.empty())
                        .filter(Optional::isPresent)
                        .flatMap(started -> {
                            Mono<Void> discard = disconnect(principal, started.orElseThrow(), resumeConfirmation.get(),
                                    activeClock.disconnect());
                            Mono<String> end = terminalEvent.updateAndGet(existing -> existing == null
                                    ? discard.then(Mono.<String>empty()).cache()
                                    : existing);
                            return end.then().onErrorResume(error -> discard);
                        }));
    }

    private Mono<Void> disconnect(SessionPrincipal principal, SessionConnectionData data, Mono<Void> confirmation,
                                  SessionDisconnectCheckpoint checkpoint) {
        if (data.resume() == null) {
            return Mono.defer(() -> sessionService.disconnectInitial(principal.sessionId(), checkpoint));
        }
        Mono<Void> confirmed = confirmation == null ? Mono.empty() : confirmation.onErrorComplete();
        return confirmed.then(Mono.defer(() -> sessionService.releaseResume(
                principal.sessionId(), principal.userId(), data.resume().token(), checkpoint)));
    }

    private Mono<Void> connectToAi(WebSocketSession browser, SessionPrincipal principal, SessionConnectionData connection,
                                   AtomicReference<Mono<String>> terminalEvent,
                                   AtomicReference<Mono<Void>> resumeConfirmation, SessionActiveClock activeClock) {
        var resume = connection.resume();
        ObjectNode data = objectMapper.valueToTree(connection.session());
        if (resume != null) {
            var checkpoint = data.putObject("checkpoint");
            checkpoint.put("schemaVersion", resume.schemaVersion());
            checkpoint.put("revision", resume.revision());
            checkpoint.set("snapshot", objectMapper.readTree(resume.snapshotJson()));
            activeClock.restore(checkpoint.path("snapshot"));
        }
        String roundId = data.path("checkpoint").path("snapshot").path("roundId").asString("");
        String logRoundId = roundId.matches("[a-zA-Z0-9_-]{1,80}") ? roundId : "unknown";
        String start = objectMapper.writeValueAsString(Map.of(
                "v", 1,
                "type", resume == null ? "session.start" : "session.resume",
                "data", data));

        var headers = new HttpHeaders();
        // AI 전송 토큰은 서버 간 핸드셰이크에만 쓰고, 토큰이 없는 로컬 설정은 그대로 지원한다.
        if (StringUtils.hasText(aiDispatchToken)) {
            headers.setBearerAuth(aiDispatchToken);
        }
        // Netty는 FE 수신 구독이 취소되면 소켓을 닫는다. AI 중계가 끝나도 마지막 송신까지 구독을 유지한다.
        Flux<WebSocketMessage> fromBrowser = browser.receive()
                .filter(SessionWebSocketHandler::isData)
                .map(message -> new WebSocketMessage(message.getType(),
                        DefaultDataBufferFactory.sharedInstance.wrap(payloadBytes(message))))
                .publish(1).refCount(2);
        Sinks.One<Boolean> resumeReady = Sinks.one();
        var resumeExpired = new AtomicBoolean();
        var upgrade = new AtomicReference<>(Upgrade.WAITING);
        // DNS/TCP와 HTTP 101까지 함께 제한하고, 이미 열린 음성 연결에는 읽기 제한을 걸지 않는다.
        Mono<Void> deadline = Mono.delay(aiConnectTimeout).flatMap(ignored ->
                upgrade.compareAndSet(Upgrade.WAITING, Upgrade.EXPIRED)
                        ? Mono.error(new java.util.concurrent.TimeoutException("AI WebSocket handshake"))
                        : Mono.never());
        Mono<Void> transport = aiClient.execute(aiUrl, headers,
                        ai -> {
                            if (!upgrade.compareAndSet(Upgrade.WAITING, Upgrade.CONNECTED)) return Mono.empty();
                            return relay(browser, ai, fromBrowser, principal, connection, start,
                                terminalEvent, resumeConfirmation, resumeReady, resumeExpired, roundId, logRoundId, activeClock);
                        });
        Mono<Void> exchange = Mono.firstWithSignal(deadline, transport)
                .onErrorResume(error -> {
                    if (upgrade.get() == Upgrade.CONNECTED || resume != null) return Mono.error(error);
                    // 같은 캐시를 cleanup에서도 기다려 다음 티켓의 시작을 이전 연결이 종료하지 못하게 한다.
                    Mono<String> reset = Mono.defer(() -> sessionService.resetUnconnectedStart(principal.sessionId()))
                            .filter(Boolean.TRUE::equals).switchIfEmpty(Mono.error(error))
                            .then(Mono.<String>empty()).cache();
                    if (!terminalEvent.compareAndSet(null, reset)) return Mono.error(error);
                    return reset.then(Mono.error(new InitialConnectFailure()));
                })
                .onErrorResume(AbortedException.class, error -> {
                    if (resumeExpired.get()) {
                        return Mono.never();
                    }
                    return terminalEvent.get() == null ? Mono.error(error) : Mono.empty();
                })
                // AI가 ACK 직후 닫아도 FE 연결에서 저장과 마지막 송신을 마친다.
                .then(Mono.defer(() -> {
                    if (resumeExpired.get()) {
                        return Mono.never();
                    }
                    Mono<String> end = terminalEvent.get();
                    return end == null ? Mono.empty() : browser.send(end.map(browser::textMessage));
                }))
                .then(Mono.defer(() -> closeIfOpen(browser, CloseStatus.NORMAL)));
        if (resume != null) {
            Mono<Void> expireResume = Mono.defer(() -> {
                Duration remaining = Duration.between(Instant.now(), resume.resumeUntil().toInstant());
                return Mono.delay(remaining.isNegative() ? Duration.ZERO : remaining)
                        .takeUntilOther(resumeReady.asMono())
                        .switchIfEmpty(Mono.never())
                        .then(Mono.defer(() -> {
                            resumeExpired.set(true);
                            return closeIfOpen(browser, CloseStatus.POLICY_VIOLATION.withReason("RESUME_TIMEOUT"));
                        }));
            });
            // 서버가 보내는 close가 FE 수신도 끝낸다. 만료 close가 쓰이기 전에 그 신호로 취소하지 않는다.
            Mono<Void> disconnected = fromBrowser.then(Mono.defer(() -> resumeExpired.get() ? Mono.never() : Mono.empty()));
            return Mono.firstWithSignal(disconnected, exchange, expireResume)
                    .doFinally(signal -> log.info("resume close sessionId={} roundId={} signal={}", principal.sessionId(), logRoundId, signal));
        }
        return Mono.firstWithSignal(fromBrowser.then(), exchange);
    }

    private Mono<Void> relay(WebSocketSession browser, WebSocketSession ai, Flux<WebSocketMessage> fromBrowser,
                             SessionPrincipal principal, SessionConnectionData connection, String start,
                             AtomicReference<Mono<String>> terminalEvent,
                             AtomicReference<Mono<Void>> resumeConfirmation, Sinks.One<Boolean> resumeReady,
                             AtomicBoolean resumeExpired, String roundId, String logRoundId, SessionActiveClock activeClock) {
        long sessionId = principal.sessionId();
        var endRequested = new AtomicBoolean();
        var pauseRequested = new AtomicBoolean();
        var resumed = new AtomicBoolean(connection.resume() == null);
        Mono<Void> closeAi = Mono.defer(() -> closeIfOpen(ai, CloseStatus.NORMAL)).cache();
        var cancelRelay = Sinks.<Void>empty();
        // AI가 세션을 초기화할 수 있게 FE 메시지보다 시작 이벤트를 먼저 보낸다.
        Mono<Void> toAi = ai.send(Flux.concat(
                Mono.fromSupplier(() -> ai.textMessage(start)),
                fromBrowser
                        .filter(message -> resumed.get() && !resumeExpired.get() && terminalEvent.get() == null)
                        .filter(message -> {
                            if (!"session.cancel".equals(event(message).path("type").asString())) return true;
                            if (endRequested.get() || pauseRequested.get()) return false;
                            String ack = objectMapper.writeValueAsString(Map.of("v", 1, "type", "session.cancelled",
                                    "data", Map.of("sessionId", connection.session().sessionId())));
                            var token = connection.resume() == null ? null : connection.resume().token();
                            Mono<String> cancelled = closeAi
                                    .then(Mono.defer(() -> sessionService.cancelRelay(sessionId, principal.userId(), token)))
                                    .thenReturn(ack).cache();
                            if (terminalEvent.compareAndSet(null, cancelled)) cancelRelay.tryEmitEmpty();
                            return false;
                        })
                        .doOnNext(message -> {
                            String type = event(message).path("type").asString();
                            if ("session.end".equals(type)) {
                                endRequested.set(true);
                            } else if ("session.pause".equals(type)) {
                                pauseRequested.set(true);
                            }
                        })));

        Flux<WebSocketMessage> relayed = ai.receive()
                .filter(SessionWebSocketHandler::isData)
                .<WebSocketMessage>handle((message, sink) -> {
                    JsonNode event = event(message);
                    String type = event.path("type").asString();
                    if ("session.cancelled".equals(type)) return;
                    if ("error".equals(type) && !event.path("data").path("fatal").asBoolean()) {
                        String code = event.path("data").path("code").asString();
                        if ("PAUSE_FAILED".equals(code) || ("UNSUPPORTED_EVENT".equals(code)
                                && event.path("data").path("message").asString("").contains("session.pause"))) pauseRequested.set(false);
                        if ("END_FAILED".equals(code)) endRequested.set(false);
                    }
                    if (resumed.get() && "session.ended".equals(type)
                            && (shouldQueueEvaluation(event.path("data"), endRequested.get()) || isEmptyTimeout(event.path("data")))) {
                        // 답변이 있는 회차는 평가를 등록하고, 답변 없는 시간 초과 회차는 종료 상태만 저장한다.
                        String ack = message.getPayloadAsText();
                        boolean emptyTimeout = isEmptyTimeout(event.path("data"));
                        terminalEvent.compareAndSet(null, Mono.defer(() -> emptyTimeout
                                        ? sessionService.end(sessionId) : sessionService.endAndQueueEvaluation(sessionId))
                                .thenReturn(ack).cache());
                        sink.complete();
                    } else if ("session.recoveredEnd".equals(type)) {
                        var data = event.path("data");
                        boolean emptyTimeout = isEmptyTimeout(data);
                        if (!resumed.get() && connection.resume() != null
                                && (emptyTimeout || (shouldQueueEvaluation(data, true) && hasCompletedTurns(data)))) {
                            if (!String.valueOf(sessionId).equals(data.path("sessionId").asString())
                                    || roundId.isBlank() || !roundId.equals(data.path("roundId").asString())) {
                                String failure = objectMapper.writeValueAsString(Map.of("v", 1, "type", "error", "data",
                                        Map.of("code", "RESUME_FAILED", "fatal", true, "message", "종료된 회차 정보를 확인하지 못했습니다.")));
                                terminalEvent.compareAndSet(null, Mono.defer(() -> sessionService.releaseResume(
                                                sessionId, principal.userId(), connection.resume().token()))
                                        .thenReturn(failure).cache());
                                sink.complete();
                                return;
                            }
                            var ended = ((ObjectNode) data).deepCopy();
                            ended.remove("sessionId");
                            ended.remove("roundId");
                            String ack = objectMapper.writeValueAsString(Map.of("v", 1, "type", "session.ended", "data", ended));
                            terminalEvent.compareAndSet(null, Mono.defer(() -> emptyTimeout
                                            ? sessionService.endLostCheckpoint(sessionId, connection.resume().token())
                                            : sessionService.completeRecoveredEvaluation(
                                                    sessionId, principal.userId(), principal.authVersion(), connection.resume().token()))
                                    .thenReturn(ack).cache());
                            sink.complete();
                        }
                    } else if (!resumed.get() && connection.resume() != null && "error".equals(type)
                            && "CHECKPOINT_LOST".equals(event.path("data").path("code").asString())) {
                        String ack = message.getPayloadAsText();
                        terminalEvent.compareAndSet(null, Mono.defer(() ->
                                sessionService.endLostCheckpoint(sessionId, connection.resume().token()))
                                .thenReturn(ack).cache());
                        sink.complete();
                    } else if ("session.paused".equals(type)) {
                        if (resumed.get() && pauseRequested.get()) {
                            var checkpoint = event.path("data").path("checkpoint");
                            var version = checkpoint.path("schemaVersion");
                            var snapshot = checkpoint.path("snapshot");
                            if (!version.isIntegralNumber() || !version.canConvertToInt() || version.asInt() <= 0
                                    || !snapshot.isObject() || snapshot.isEmpty()) {
                                sink.error(new IllegalStateException("저장할 체크포인트가 유효하지 않습니다."));
                                return;
                            }
                            // 체크포인트는 BE에 저장하고 FE에는 일시정지가 확정됐다는 결과만 보낸다.
                            String ack = objectMapper.writeValueAsString(Map.of("v", 1, "type", "session.paused",
                                    "data", Map.of("sessionId", connection.session().sessionId())));
                            String timedSnapshot = activeClock.checkpoint((ObjectNode) snapshot).toString();
                            terminalEvent.compareAndSet(null, Mono.defer(() -> sessionService.pause(
                                            sessionId, principal.userId(), version.asInt(), timedSnapshot))
                                    .filter(Boolean.TRUE::equals)
                                    .switchIfEmpty(Mono.error(new IllegalStateException("회차를 일시정지할 수 없습니다.")))
                                    .thenReturn(ack).cache());
                            sink.complete();
                        }
                    } else {
                        sink.next(copy(message, browser));
                    }
                });
        Mono<Void> toBrowser = browser.send(relayed.concatMap(message -> {
            var envelope = event(message);
            String type = envelope.path("type").asString();
            if (connection.resume() == null && "session.ready".equals(type)) {
                activeClock.start();
            }
            if (resumed.get() && "question.ask".equals(type)) {
                activeClock.deliver(envelope.path("data").path("turnId").asString(""));
            }
            if ("session.checkpoint".equals(type)) {
                var data = envelope.path("data");
                var snapshot = data.path("snapshot");
                org.springframework.core.io.buffer.DataBufferUtils.release(message.getPayload());
                if (!resumed.get() || data.path("schemaVersion").asInt() != 1 || !snapshot.isObject() || snapshot.isEmpty()) {
                    return Mono.error(new IllegalStateException("복구 체크포인트가 유효하지 않습니다."));
                }
                var token = connection.resume() == null ? null : connection.resume().token();
                return sessionService.saveCheckpoint(sessionId, token, activeClock.checkpoint((ObjectNode) snapshot).toString())
                        .filter(Boolean.TRUE::equals)
                        .switchIfEmpty(Mono.error(new IllegalStateException("체크포인트 연결 세대가 만료됐습니다.")))
                        .then(Mono.<WebSocketMessage>empty());
            }
            if (connection.resume() == null) return Mono.just(message);
            if (!"session.resumed".equals(type) || resumed.get()) {
                return Mono.just(message);
            }
            String ack = message.getPayloadAsText();
            org.springframework.core.io.buffer.DataBufferUtils.release(message.getPayload());
            Mono<Void> confirmed = resumeConfirmation.updateAndGet(existing -> existing != null ? existing
                    : sessionService.confirmResume(sessionId, principal.userId(), principal.authVersion(),
                                    connection.resume().token())
                            .doOnSubscribe(ignored -> log.info("resume confirm begin sessionId={} roundId={}", sessionId, logRoundId))
                            .doOnNext(stored -> log.info("resume confirm sessionId={} roundId={} stored={}", sessionId, logRoundId, stored))
                            .filter(Boolean.TRUE::equals)
                            .switchIfEmpty(Mono.error(new IllegalStateException("회차를 재개할 수 없습니다.")))
                            .then().cache());
            return confirmed.then(Mono.fromSupplier(() -> {
                activeClock.start();
                resumed.set(true);
                resumeReady.tryEmitValue(true);
                return browser.textMessage(ack);
            }));
        }, 0));

        // AI 소켓이 닫혀 송신이 끝나도 남은 AI 수신 프레임을 처리한다.
        return Mono.firstWithSignal(cancelRelay.asMono(), toBrowser, toAi.then(Mono.never()))
                .then(closeAi)
                .onErrorResume(error -> closeIfOpen(ai, CloseStatus.SERVER_ERROR)
                        .then(Mono.error(error)));
    }

    private static boolean shouldQueueEvaluation(JsonNode data, boolean endRequested) {
        return switch (data.path("reason").asString()) {
            case "USER" -> endRequested;
            // 자동 종료는 FE 요청 없이 오므로 실제 답변이 한 건 이상 있을 때만 평가한다.
            case "QUESTIONS_EXHAUSTED", "TIME_LIMIT" -> hasCompletedTurns(data);
            default -> false;
        };
    }

    private static boolean hasCompletedTurns(JsonNode data) {
        JsonNode completed = data.path("completedTurns");
        return completed.isIntegralNumber() && completed.canConvertToInt() && completed.intValue() > 0;
    }

    private static boolean isEmptyTimeout(JsonNode data) {
        JsonNode completed = data.path("completedTurns");
        return "TIME_LIMIT".equals(data.path("reason").asString())
                && completed.isIntegralNumber() && completed.canConvertToInt() && completed.intValue() == 0;
    }

    private JsonNode event(WebSocketMessage message) {
        if (message.getType() != WebSocketMessage.Type.TEXT) {
            return objectMapper.missingNode();
        }
        try {
            var event = objectMapper.readTree(message.getPayloadAsText());
            if (event == null || !event.isObject()) {
                return objectMapper.missingNode();
            }
            var version = event.path("v");
            return version.isIntegralNumber() && version.asInt() == 1 && event.path("data").isObject()
                    ? event : objectMapper.missingNode();
        } catch (JacksonException ignored) {
            return objectMapper.missingNode();
        }
    }

    private static boolean isData(WebSocketMessage message) {
        return message.getType() == WebSocketMessage.Type.TEXT
                || message.getType() == WebSocketMessage.Type.BINARY;
    }

    private static WebSocketMessage copy(WebSocketMessage message, WebSocketSession target) {
        if (message.getType() == WebSocketMessage.Type.TEXT) {
            return target.textMessage(message.getPayloadAsText());
        }

        return target.binaryMessage(factory -> factory.wrap(payloadBytes(message)));
    }

    private static byte[] payloadBytes(WebSocketMessage message) {
        var payload = message.getPayload();
        byte[] bytes = new byte[payload.readableByteCount()];
        payload.read(bytes);
        return bytes;
    }

    private static Mono<Void> closeIfOpen(WebSocketSession session, CloseStatus status) {
        return session.isOpen() ? session.close(status) : Mono.empty();
    }

    public record SessionPrincipal(long sessionId, long userId, int authVersion) {}
}
