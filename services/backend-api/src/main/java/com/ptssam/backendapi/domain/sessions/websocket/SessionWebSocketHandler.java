package com.ptssam.backendapi.domain.sessions.websocket;

import com.ptssam.backendapi.domain.sessions.service.SessionService;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.security.core.Authentication;
import org.springframework.stereotype.Component;
import org.springframework.web.reactive.socket.CloseStatus;
import org.springframework.web.reactive.socket.WebSocketHandler;
import org.springframework.web.reactive.socket.WebSocketMessage;
import org.springframework.web.reactive.socket.WebSocketSession;
import org.springframework.web.reactive.socket.client.ReactorNettyWebSocketClient;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;
import tools.jackson.databind.ObjectMapper;

import java.net.URI;
import java.util.Map;

@Slf4j
@Component
public class SessionWebSocketHandler implements WebSocketHandler {

    private final SessionService sessionService;
    private final ObjectMapper objectMapper;
    private final URI aiUrl;
    private final ReactorNettyWebSocketClient aiClient = new ReactorNettyWebSocketClient();

    public SessionWebSocketHandler(
            SessionService sessionService,
            ObjectMapper objectMapper,
            @Value("${app.ws.ai-url}") URI aiUrl
    ) {
        this.sessionService = sessionService;
        this.objectMapper = objectMapper;
        this.aiUrl = aiUrl;
    }

    @Override
    public Mono<Void> handle(WebSocketSession browser) {
        return browser.getHandshakeInfo().getPrincipal()
                .ofType(Authentication.class)
                .map(Authentication::getPrincipal)
                .ofType(SessionPrincipal.class)
                .switchIfEmpty(Mono.error(new IllegalStateException("세션 인증 정보 없음")))
                .flatMap(principal -> relaySession(browser, principal))
                .onErrorResume(error -> {
                    // 예외 메시지나 접속 URL에 티켓이 들어갈 수 있어 예외 타입만 기록함
                    log.warn("세션 WebSocket 중계 실패 ({})", error.getClass().getSimpleName());
                    return closeIfOpen(browser, CloseStatus.SERVER_ERROR.withReason("STREAM_FAILED"));
                });
    }

    private Mono<Void> relaySession(WebSocketSession browser, SessionPrincipal principal) {
        // 연결을 획득한 요청만 AI에 접속하고, 정상 종료·오류·취소 모두 세션을 종료한다.
        return Mono.usingWhen(
                sessionService.start(principal.sessionId(), principal.userId()),
                started -> started
                        ? connectToAi(browser, principal.sessionId())
                        : closeIfOpen(browser, CloseStatus.POLICY_VIOLATION.withReason("SESSION_IN_USE")),
                started -> started ? sessionService.end(principal.sessionId()) : Mono.empty());
    }

    private Mono<Void> connectToAi(WebSocketSession browser, long sessionId) {
        String start = objectMapper.writeValueAsString(Map.of(
                "v", 1,
                "type", "session.start",
                "data", Map.of("sessionId", Long.toString(sessionId))));

        return aiClient.execute(aiUrl, ai -> relay(browser, ai, start))
                .then(Mono.defer(() -> closeIfOpen(browser, CloseStatus.NORMAL)));
    }

    private Mono<Void> relay(WebSocketSession browser, WebSocketSession ai, String start) {
        // AI가 세션을 초기화할 수 있게 FE 메시지보다 시작 이벤트를 먼저 보낸다.
        Mono<Void> toAi = ai.send(Flux.concat(
                Mono.fromSupplier(() -> ai.textMessage(start)),
                browser.receive()
                        .filter(SessionWebSocketHandler::isData)
                        .map(message -> copy(message, ai))));

        Mono<Void> toBrowser = browser.send(ai.receive()
                .filter(SessionWebSocketHandler::isData)
                .map(message -> copy(message, browser)));

        // 한 방향이 끝나거나 실패하면 다른 방향도 취소한다.
        return Mono.firstWithSignal(toAi, toBrowser)
                .then(Mono.defer(() -> closeIfOpen(ai, CloseStatus.NORMAL)))
                .onErrorResume(error -> closeIfOpen(ai, CloseStatus.SERVER_ERROR)
                        .then(Mono.error(error)));
    }

    private static boolean isData(WebSocketMessage message) {
        return message.getType() == WebSocketMessage.Type.TEXT
                || message.getType() == WebSocketMessage.Type.BINARY;
    }

    private static WebSocketMessage copy(WebSocketMessage message, WebSocketSession target) {
        if (message.getType() == WebSocketMessage.Type.TEXT) {
            return target.textMessage(message.getPayloadAsText());
        }

        var payload = message.getPayload();
        byte[] bytes = new byte[payload.readableByteCount()];
        payload.read(bytes);
        return target.binaryMessage(factory -> factory.wrap(bytes));
    }

    private static Mono<Void> closeIfOpen(WebSocketSession session, CloseStatus status) {
        return session.isOpen() ? session.close(status) : Mono.empty();
    }

    public record SessionPrincipal(long sessionId, long userId) {}
}
