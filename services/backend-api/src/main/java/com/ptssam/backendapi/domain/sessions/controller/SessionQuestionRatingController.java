package com.ptssam.backendapi.domain.sessions.controller;

import com.ptssam.backendapi.domain.sessions.dto.QuestionRatingResponse;
import com.ptssam.backendapi.domain.sessions.service.SessionQuestionRatingService;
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
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import jakarta.validation.Valid;
import com.ptssam.backendapi.domain.sessions.dto.QuestionRatingRequest;
import org.springframework.web.bind.annotation.RestController;
import reactor.core.publisher.Mono;

import java.util.List;

@RestController
@RequestMapping("/sessions/{sessionId}/question-ratings")
@RequiredArgsConstructor
public class SessionQuestionRatingController {
    private final SessionQuestionRatingService ratings;

    // 보고서 화면에서 질문별로 선택한 평가를 복원한다.
    @GetMapping
    public Mono<ResponseEntity<ApiResponse<List<QuestionRatingResponse>>>> list(
            @CurrentSecurityContext(expression = "authentication.details") JwtService.AccessClaims claims,
            @PathVariable @Positive(message = "세션 ID는 양수여야 합니다.") long sessionId) {
        return ratings.list(sessionId, claims).map(items -> ResponseEntity.ok().cacheControl(CacheControl.noStore())
                .body(ApiResponse.of(HttpStatus.OK, "질문 평가를 조회했습니다.", items)));
    }

    // 질문에 좋아요 또는 별로예요를 선택하면 선택 이유까지 함께 저장한다.
    @PutMapping("/{questionRef}")
    public Mono<ResponseEntity<ApiResponse<QuestionRatingResponse>>> save(
            @CurrentSecurityContext(expression = "authentication.details") JwtService.AccessClaims claims,
            @PathVariable @Positive(message = "세션 ID는 양수여야 합니다.") long sessionId,
            @PathVariable @NotBlank(message = "질문 참조값은 비워둘 수 없습니다.") String questionRef,
            @Valid @RequestBody QuestionRatingRequest request) {
        return ratings.save(sessionId, questionRef, claims, request)
                .map(item -> ApiResponse.respond(HttpStatus.OK, "질문 평가를 저장했습니다.", item));
    }

    // 선택한 평가를 다시 누르면 해당 질문의 평가를 취소한다.
    @DeleteMapping("/{questionRef}")
    public Mono<ResponseEntity<Void>> delete(
            @CurrentSecurityContext(expression = "authentication.details") JwtService.AccessClaims claims,
            @PathVariable @Positive(message = "세션 ID는 양수여야 합니다.") long sessionId,
            @PathVariable @NotBlank(message = "질문 참조값은 비워둘 수 없습니다.") String questionRef) {
        return ratings.delete(sessionId, questionRef, claims).thenReturn(ResponseEntity.noContent().build());
    }
}
