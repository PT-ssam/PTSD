package com.ptssam.backendapi.domain.sessions;

import com.ptssam.backendapi.domain.sessions.service.SessionService;
import com.ptssam.backendapi.domain.sessions.websocket.SessionWebSocketHandler;
import com.ptssam.backendapi.domain.sessions.websocket.SessionWebSocketHandler.SessionPrincipal;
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

class SessionWebSocketCancellationTest {

    @Test
    void endsAnOwnedSessionWhenTheBrowserDisconnectsWhileStartIsCommitting() {
        var sessions = mock(SessionService.class);
        var browser = mock(WebSocketSession.class);
        var handshake = mock(HandshakeInfo.class);
        var principal = UsernamePasswordAuthenticationToken.authenticated(new SessionPrincipal(3L, 7L, 2), null, List.of());
        when(browser.getHandshakeInfo()).thenReturn(handshake);
        when(handshake.getPrincipal()).thenReturn(Mono.just(principal));
        var startResult = Sinks.<Boolean>one();
        when(sessions.start(3L, 7L, 2)).thenReturn(startResult.asMono());
        when(sessions.end(3L)).thenReturn(Mono.empty());
        var handler = new SessionWebSocketHandler(sessions, new ObjectMapper(), URI.create("ws://127.0.0.1:1"));

        var subscription = handler.handle(browser).subscribe();
        verify(sessions).start(3L, 7L, 2);
        subscription.dispose();
        verify(sessions, never()).end(3L);

        startResult.tryEmitValue(true);
        verify(sessions).end(3L);
        verifyNoMoreInteractions(sessions);
    }
}
