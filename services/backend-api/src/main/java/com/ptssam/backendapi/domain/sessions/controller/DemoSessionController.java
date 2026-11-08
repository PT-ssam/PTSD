package com.ptssam.backendapi.domain.sessions.controller;

import com.ptssam.backendapi.domain.sessions.service.DemoSessionService;
import com.ptssam.backendapi.global.response.ApiResponse;
import jakarta.validation.Valid;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Positive;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Profile;
import org.springframework.http.CacheControl;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Mono;

import java.util.UUID;

@RestController
@Profile("ws-demo")
public class DemoSessionController {

    private final DemoSessionService demoSessionService;
    private final long demoProjectId;

    public DemoSessionController(
            DemoSessionService demoSessionService,
            @Value("${app.ws.demo-project-id}") long demoProjectId
    ) {
        this.demoSessionService = demoSessionService;
        this.demoProjectId = demoProjectId;
    }

    // FE에서 세션생성 요청 보내는곳
    // userId는 요청 Body 대신 기존 JWT 필터가 검증한 principal에서 꺼낸다.
    @PostMapping("/sessions")
    public Mono<ResponseEntity<ApiResponse<SessionResponse>>> create(
            @AuthenticationPrincipal Long userId,
            @Valid @RequestBody CreateSessionRequest request
    ) {
        // TODO: 프로젝트 테이블이 붙으면 이 자리를 프로젝트 소유권·자료 준비 상태 조회로 교체한다.
        if (request.projectId() != demoProjectId) {
            return Mono.error(new ResponseStatusException(
                    HttpStatus.NOT_FOUND, "샘플 프로젝트를 찾을 수 없습니다."));
        }

        return demoSessionService.create(userId)
                .map(id -> ApiResponse.respond(
                        HttpStatus.CREATED,
                        "리허설 회차를 생성했습니다.",
                        new SessionResponse(id)));
    }

    // POST는 기존 JWT·CSRF 인증 체인을 탄다.(ws체인 안탐)
    // 티켓은 다음 GET 업그레이드 요청에서 한 번 쓴다.
    @PostMapping("/ws/sessions/{sessionId}/ticket")
    public Mono<ResponseEntity<ApiResponse<DemoSessionService.TicketResponse>>> issueTicket(
            @AuthenticationPrincipal Long userId,
            @PathVariable("sessionId") UUID sessionId
    ) {
        return demoSessionService.issueTicket(sessionId.toString(), userId)
                .map(ticket -> ResponseEntity.ok()
                        .cacheControl(CacheControl.noStore())
                        .body(ApiResponse.of(HttpStatus.OK, "접속 티켓을 발급했습니다.", ticket)));
    }


    public record CreateSessionRequest(@NotNull @Positive Long projectId) {}

    public record SessionResponse(String sessionId) {}
}
