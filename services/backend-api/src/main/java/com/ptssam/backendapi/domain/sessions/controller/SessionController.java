package com.ptssam.backendapi.domain.sessions.controller;

import com.ptssam.backendapi.domain.sessions.service.SessionService;
import com.ptssam.backendapi.global.response.ApiResponse;
import jakarta.validation.Valid;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Positive;
import lombok.RequiredArgsConstructor;
import org.springframework.context.annotation.Profile;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RestController;
import reactor.core.publisher.Mono;

@RestController
@Profile("!ws-demo")
@RequiredArgsConstructor
public class SessionController {

    private final SessionService sessionService;

    @PostMapping("/sessions")
    public Mono<ResponseEntity<ApiResponse<SessionResponse>>> create(
            @AuthenticationPrincipal Long userId,
            @Valid @RequestBody CreateSessionRequest request
    ) {
        // 세션 소유자는 인증된 사용자 ID로 정한다.
        return sessionService.create(request.projectId(), userId)
                .map(id -> ApiResponse.respond(
                        HttpStatus.CREATED, "세션을 생성했습니다.", new SessionResponse(id.toString())));
    }

    public record CreateSessionRequest(
            @NotNull(message = "프로젝트 ID는 필수입니다.")
            @Positive(message = "프로젝트 ID는 양수여야 합니다.")
            Long projectId
    ) {}

    public record SessionResponse(String sessionId) {}
}
