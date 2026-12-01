package com.ptssam.backendapi.domain.sessions.service;

import com.ptssam.backendapi.domain.sessions.dto.SessionQuestionBookmarkResponse;
import com.ptssam.backendapi.domain.sessions.repository.SessionQuestionBookmarkRepository;
import lombok.RequiredArgsConstructor;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Mono;

import java.util.List;

@Service
@RequiredArgsConstructor
public class SessionQuestionBookmarkService {
    private final SessionQuestionBookmarkRepository bookmarks;

    // 평가 완료된 내 회차에서 실제로 본 질문에 답변한 경우에만 등록한다.
    public Mono<Void> save(long sessionId, String questionRef, long userId, int authVersion) {
        return bookmarks.save(sessionId, questionRef, userId, authVersion).flatMap(result -> {
            if (!result.owned()) {
                return Mono.error(sessionNotFound());
            }
            if (result.duplicate()) {
                return Mono.error(new ResponseStatusException(
                        HttpStatus.CONFLICT, "보고서에 동일한 질문 참조값이 여러 건 있습니다."));
            }
            if (!result.answered()) {
                return Mono.error(new ResponseStatusException(
                        HttpStatus.BAD_REQUEST, "답변을 남긴 질문만 북마크할 수 있습니다."));
            }
            return Mono.empty();
        });
    }

    // 이미 북마크를 해제한 경우에도 같은 요청을 다시 보낼 수 있다.
    public Mono<Void> delete(long sessionId, String questionRef, long userId, int authVersion) {
        return bookmarks.delete(sessionId, questionRef, userId, authVersion)
                .filter(Boolean.TRUE::equals)
                .switchIfEmpty(Mono.error(sessionNotFound()))
                .then();
    }

    // 프로젝트 전체 또는 보고서 화면에서 지정한 한 회차의 북마크를 조회한다.
    public Mono<List<SessionQuestionBookmarkResponse>> list(long projectId, Long sessionId,
                                                           long userId, int authVersion) {
        return bookmarks.findOwned(projectId, sessionId, userId, authVersion)
                .switchIfEmpty(Mono.error(new ResponseStatusException(
                        HttpStatus.NOT_FOUND, "프로젝트를 찾을 수 없습니다.")));
    }

    private static ResponseStatusException sessionNotFound() {
        return new ResponseStatusException(HttpStatus.NOT_FOUND, "평가 완료된 회차를 찾을 수 없습니다.");
    }
}
