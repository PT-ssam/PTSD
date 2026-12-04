package com.ptssam.backendapi.domain.sessions;

import com.ptssam.backendapi.domain.sessions.dto.SessionDisconnectCheckpoint;
import com.ptssam.backendapi.domain.sessions.dto.SessionStartData;
import com.ptssam.backendapi.domain.sessions.entity.SessionMode;
import com.ptssam.backendapi.domain.sessions.service.SessionService;
import com.ptssam.backendapi.domain.sessions.websocket.SessionWebSocketHandler.SessionPrincipal;
import com.ptssam.backendapi.domain.sessions.websocket.SessionWebSocketHandler;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.web.reactive.socket.HandshakeInfo;
import org.springframework.web.reactive.socket.WebSocketSession;
import reactor.core.publisher.Mono;
import reactor.core.publisher.Sinks;
import tools.jackson.databind.ObjectMapper;

import java.net.URI;
import java.util.List;

import static org.mockito.Mockito.*;

@DisplayName("[공통] 세션 웹소켓 · 시작 중 연결 취소")
class SessionWebSocketCancellationTest {

    @Test
    @DisplayName("세션 시작 결과 대기 중 연결 취소 → 시작 성공 확인 후 체크포인트 기준으로 단절 처리")
    void handlesAnOwnedSessionWhenTheBrowserDisconnectsWhileStartIsCommitting() {
        var sessions = mock(SessionService.class);
        var browser = mock(WebSocketSession.class);
        var handshake = mock(HandshakeInfo.class);
        var principal = UsernamePasswordAuthenticationToken.authenticated(new SessionPrincipal(3L, 7L, 2), null, List.of());
        when(browser.getHandshakeInfo()).thenReturn(handshake);
        when(handshake.getPrincipal()).thenReturn(Mono.just(principal));
        var startResult = Sinks.<SessionStartData>one();
        when(sessions.start(3L, 7L, 2)).thenReturn(startResult.asMono());
        var checkpoint = new SessionDisconnectCheckpoint(0, null);
        when(sessions.disconnectInitial(3L, checkpoint)).thenReturn(Mono.empty());
        var handler = new SessionWebSocketHandler(sessions, new ObjectMapper(), URI.create("ws://127.0.0.1:1"), "");

        var subscription = handler.handle(browser).subscribe();
        verify(sessions).start(3L, 7L, 2);
        subscription.dispose();
        verify(sessions, never()).disconnectInitial(3L, checkpoint);

        startResult.tryEmitValue(new SessionStartData("3", "5", SessionMode.PRACTICE, 1, "8", List.of("11")));
        verify(sessions).disconnectInitial(3L, checkpoint);
        verifyNoMoreInteractions(sessions);
    }
}
