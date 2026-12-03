package com.ptssam.backendapi.domain.sessions.service;

import com.ptssam.backendapi.domain.sessions.dto.QuestionRatingRequest;
import com.ptssam.backendapi.domain.sessions.dto.QuestionRatingResponse;
import com.ptssam.backendapi.domain.sessions.repository.SessionQuestionRatingRepository;
import com.ptssam.backendapi.global.security.JwtService.AccessClaims;
import lombok.RequiredArgsConstructor;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Mono;

import java.util.List;

@Service
@RequiredArgsConstructor
public class SessionQuestionRatingService {
    private final SessionQuestionRatingRepository ratings;

    // 본인 회차의 질문 하나에 평가와 이유를 함께 저장하거나 교체한다.
    public Mono<QuestionRatingResponse> save(long id, String ref, AccessClaims claims, QuestionRatingRequest request) {
        return checkTarget(ratings.save(id, ref, claims, request))
                .thenReturn(new QuestionRatingResponse(ref, request.rating(), request.reason()));
    }

    // 보고서에 존재하는 질문이면 이미 취소한 평가도 다시 취소할 수 있다.
    public Mono<Void> delete(long id, String ref, AccessClaims claims) {
        return checkTarget(ratings.delete(id, ref, claims));
    }

    // 보고서 화면에 표시할 내 질문 평가를 한 번에 조회한다.
    public Mono<List<QuestionRatingResponse>> list(long id, AccessClaims claims) {
        return ratings.list(id, claims).switchIfEmpty(Mono.error(notFound()));
    }

    private Mono<Void> checkTarget(Mono<Integer> matches) {
        return matches.filter(count -> count > 0).switchIfEmpty(Mono.error(notFound()))
                .flatMap(count -> count == 1 ? Mono.empty() : Mono.error(new ResponseStatusException(
                        HttpStatus.CONFLICT, "보고서에 동일한 질문 참조값이 여러 건 있습니다.")));
    }

    private ResponseStatusException notFound() {
        return new ResponseStatusException(HttpStatus.NOT_FOUND, "회차 보고서 또는 질문을 찾을 수 없습니다.");
    }
}
