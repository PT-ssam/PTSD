package com.ptssam.backendapi.domain.sessions.controller;

import com.ptssam.backendapi.domain.sessions.dto.SessionQuestionBookmarkResponse;
import com.ptssam.backendapi.domain.sessions.service.SessionQuestionBookmarkService;
import com.ptssam.backendapi.global.response.ApiResponse;
import com.ptssam.backendapi.global.security.JwtService;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Positive;
import lombok.RequiredArgsConstructor;
import org.springframework.http.CacheControl;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.security.core.annotation.CurrentSecurityContext;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import reactor.core.publisher.Mono;

import java.util.List;

@RestController
@RequiredArgsConstructor
public class SessionQuestionBookmarkController {
    private final SessionQuestionBookmarkService bookmarks;

    // 보고서에서 골라 둔 질문을 해당 회차에 북마크한다.
    @PutMapping("/sessions/{sessionId}/bookmarks/{questionRef}")
    public Mono<ResponseEntity<Void>> save(
            @CurrentSecurityContext(expression = "authentication.details") JwtService.AccessClaims claims,
            @PathVariable @Positive long sessionId, @PathVariable @NotBlank String questionRef) {
        return bookmarks.save(sessionId, questionRef, claims.userId(), claims.authVersion())
                .thenReturn(ResponseEntity.noContent().build());
    }

    // 선택한 회차의 질문 북마크를 해제한다.
    @DeleteMapping("/sessions/{sessionId}/bookmarks/{questionRef}")
    public Mono<ResponseEntity<Void>> delete(
            @CurrentSecurityContext(expression = "authentication.details") JwtService.AccessClaims claims,
            @PathVariable @Positive long sessionId, @PathVariable @NotBlank String questionRef) {
        return bookmarks.delete(sessionId, questionRef, claims.userId(), claims.authVersion())
                .thenReturn(ResponseEntity.noContent().build());
    }

    // 로그인한 사용자의 프로젝트 북마크를 최신 등록순으로 반환한다.
    @GetMapping("/project/{projectId}/bookmarks")
    public Mono<ResponseEntity<ApiResponse<List<SessionQuestionBookmarkResponse>>>> list(
            @CurrentSecurityContext(expression = "authentication.details") JwtService.AccessClaims claims,
            @PathVariable @Positive long projectId, @RequestParam(required = false) @Positive Long sessionId) {
        return bookmarks.list(projectId, sessionId, claims.userId(), claims.authVersion())
                .map(items -> ResponseEntity.ok().cacheControl(CacheControl.noStore())
                        .body(ApiResponse.of(HttpStatus.OK, "질문 북마크를 조회했습니다.", items)));
    }
}
