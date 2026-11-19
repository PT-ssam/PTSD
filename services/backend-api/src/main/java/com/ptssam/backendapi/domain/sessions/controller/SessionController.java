package com.ptssam.backendapi.domain.sessions.controller;

import com.ptssam.backendapi.domain.sessions.entity.SessionMode;
import com.ptssam.backendapi.domain.sessions.service.SessionService;
import com.ptssam.backendapi.global.response.ApiResponse;
import com.ptssam.backendapi.global.security.JwtService;
import jakarta.validation.Valid;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Positive;
import lombok.RequiredArgsConstructor;
import org.springframework.http.CacheControl;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.security.core.annotation.CurrentSecurityContext;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RestController;
import reactor.core.publisher.Mono;

@RestController
@RequiredArgsConstructor
public class SessionController {

    private final SessionService sessionService;

    @PostMapping("/sessions")
    public Mono<ResponseEntity<ApiResponse<SessionResponse>>> create(
            @AuthenticationPrincipal Long userId,
            @Valid @RequestBody CreateSessionRequest request
    ) {
        // 세션 소유자는 인증된 사용자 ID로 정한다.
        return sessionService.create(request.projectId(), userId, request.mode())
                .map(id -> ApiResponse.respond(
                        HttpStatus.CREATED, "세션을 생성했습니다.", new SessionResponse(id.toString())));
    }

    @PostMapping("/ws/sessions/{sessionId}/ticket")
    public Mono<ResponseEntity<ApiResponse<SessionService.TicketResponse>>> issueTicket(
            @CurrentSecurityContext(expression = "authentication.details") JwtService.AccessClaims claims,
            @PathVariable("sessionId") @Positive(message = "세션 ID는 양수여야 합니다.") long sessionId
    ) {
        // 티켓이 담긴 응답을 브라우저나 프록시 캐시에 저장하지 않게 한다.
        return sessionService.issueTicket(sessionId, claims.userId(), claims.authVersion())
                .map(ticket -> ResponseEntity.ok()
                        .cacheControl(CacheControl.noStore())
                        .body(ApiResponse.of(HttpStatus.OK, "접속 티켓을 발급했습니다.", ticket)));
    }

    public record CreateSessionRequest(
            @NotNull(message = "프로젝트 ID는 필수입니다.")
            @Positive(message = "프로젝트 ID는 양수여야 합니다.")
            Long projectId,
            SessionMode mode
    ) {
        public CreateSessionRequest {
            // 기존 FE와 mock은 projectId만 보낸다.
            if (mode == null) mode = SessionMode.PRACTICE;
        }
    }

    public record SessionResponse(String sessionId) {}
}
