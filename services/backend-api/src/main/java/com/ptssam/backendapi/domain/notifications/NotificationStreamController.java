package com.ptssam.backendapi.domain.notifications;

import com.ptssam.backendapi.global.security.JwtService.AccessClaims;
import lombok.RequiredArgsConstructor;
import org.springframework.http.MediaType;
import org.springframework.http.codec.ServerSentEvent;
import org.springframework.http.server.reactive.ServerHttpResponse;
import org.springframework.security.core.annotation.CurrentSecurityContext;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;
import reactor.core.publisher.Flux;

@RestController
@RequiredArgsConstructor
public class NotificationStreamController {
    private final NotificationStreamPublisher publisher;

    // 로그인한 사용자의 알림만 전달하고 액세스 토큰 만료 시 스트림을 닫는다.
    @GetMapping(value = "/notifications/stream", produces = MediaType.TEXT_EVENT_STREAM_VALUE)
    public Flux<ServerSentEvent<String>> stream(
            @CurrentSecurityContext(expression = "authentication.details") AccessClaims claims,
            ServerHttpResponse response) {
        response.getHeaders().setCacheControl("no-store");
        response.getHeaders().set("X-Accel-Buffering", "no");
        return publisher.stream(claims.userId(), claims.expiresAt());
    }
}
