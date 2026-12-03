package com.ptssam.backendapi.domain.sessions.controller;

import com.ptssam.backendapi.domain.sessions.dto.SessionConnectionConflict;
import com.ptssam.backendapi.domain.sessions.dto.CreateSessionRequest;
import com.ptssam.backendapi.domain.sessions.dto.SessionReportResponse;
import com.ptssam.backendapi.domain.sessions.service.SessionAudioProxyService;
import com.ptssam.backendapi.domain.sessions.service.SessionService;
import com.ptssam.backendapi.global.response.ApiResponse;
import com.ptssam.backendapi.global.security.JwtService;
import jakarta.validation.Valid;
import jakarta.validation.constraints.Positive;
import lombok.RequiredArgsConstructor;
import org.springframework.http.CacheControl;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.security.core.annotation.CurrentSecurityContext;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RestController;
import reactor.core.publisher.Mono;

@RestController
@RequiredArgsConstructor
public class SessionController {

    private final SessionService sessionService;
    private final SessionAudioProxyService sessionAudioProxyService;

    @PostMapping("/sessions")
    public Mono<ResponseEntity<ApiResponse<SessionResponse>>> create(
            @AuthenticationPrincipal Long userId,
            @Valid @RequestBody CreateSessionRequest request
    ) {
        // 세션 소유자는 인증된 사용자 ID로 정한다.
        return sessionService.create(request.projectId(), userId, request.mode(),
                        request.personaSetId(), request.sourceSessionId(), request.participantPersonaIds(),
                        request.fieldDataSelections())
                .map(id -> ApiResponse.respond(
                        HttpStatus.CREATED, "세션을 생성했습니다.", new SessionResponse(id.toString())));
    }

    @GetMapping("/sessions/{sessionId}/connection-conflict")
    public Mono<ResponseEntity<ApiResponse<SessionConnectionConflict>>> connectionConflict(
            @CurrentSecurityContext(expression = "authentication.details") JwtService.AccessClaims claims,
            @PathVariable("sessionId") @Positive long sessionId
    ) {
        return sessionService.findConnectionConflict(sessionId, claims.userId(), claims.authVersion())
                .map(conflict -> ResponseEntity.ok().cacheControl(CacheControl.noStore())
                        .body(ApiResponse.of(HttpStatus.OK, "접속을 차단한 회차입니다.", conflict)))
                .defaultIfEmpty(ResponseEntity.noContent().cacheControl(CacheControl.noStore()).build());
    }

    @PostMapping("/sessions/{sessionId}/cancel")
    public Mono<ResponseEntity<Void>> cancel(
            @CurrentSecurityContext(expression = "authentication.details") JwtService.AccessClaims claims,
            @PathVariable("sessionId") @Positive long sessionId
    ) {
        return sessionService.cancel(sessionId, claims.userId(), claims.authVersion())
                .thenReturn(ResponseEntity.noContent().build());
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

    // 회차 소유자가 평가 진행 상태와 저장된 보고서를 조회한다.
    @GetMapping("/sessions/{sessionId}/report")
    public Mono<ResponseEntity<ApiResponse<SessionReportResponse>>> report(
            @CurrentSecurityContext(expression = "authentication.details") JwtService.AccessClaims claims,
            @PathVariable("sessionId") @Positive(message = "세션 ID는 양수여야 합니다.") long sessionId
    ) {
        return sessionService.findReport(sessionId, claims.userId(), claims.authVersion())
                .map(report -> ResponseEntity.ok().cacheControl(CacheControl.noStore())
                        .body(ApiResponse.of(HttpStatus.OK, "세션 평가 상태를 조회했습니다.", report)));
    }

    // 회차 소유자가 특정 턴의 답변 녹음(WAV)을 재생한다.
    @GetMapping("/sessions/{sessionId}/turns/{turnId}/audio")
    public Mono<ResponseEntity<byte[]>> turnAudio(
            @CurrentSecurityContext(expression = "authentication.details") JwtService.AccessClaims claims,
            @PathVariable("sessionId") @Positive(message = "세션 ID는 양수여야 합니다.") long sessionId,
            @PathVariable("turnId") String turnId
    ) {
        return sessionService.findReport(sessionId, claims.userId(), claims.authVersion())
                .then(Mono.defer(() -> sessionAudioProxyService.fetchTurnAudio(sessionId, turnId)))
                .map(bytes -> ResponseEntity.ok()
                        .contentType(MediaType.parseMediaType("audio/wav"))
                        .cacheControl(CacheControl.noStore())
                        .body(bytes));
    }

    public record SessionResponse(String sessionId) {}
}
