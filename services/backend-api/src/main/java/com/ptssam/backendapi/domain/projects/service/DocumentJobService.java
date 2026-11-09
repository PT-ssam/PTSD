package com.ptssam.backendapi.domain.projects.service;

import com.ptssam.backendapi.domain.projects.dto.DocumentJobResponse;
import com.ptssam.backendapi.domain.projects.repository.DocumentJobRepository;
import lombok.RequiredArgsConstructor;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Mono;

@Service
@RequiredArgsConstructor
public class DocumentJobService {

    private final DocumentJobRepository repository;

    // 소유한 프로젝트의 분석 상태를 조회한다. 업로드 중이면 분석 작업이 아직 없을 수 있다.
    public Mono<DocumentJobResponse> getStatus(long userId, long projectId) {
        return repository.findOwned(projectId, userId)
                .switchIfEmpty(Mono.error(new ResponseStatusException(HttpStatus.NOT_FOUND, "프로젝트를 찾을 수 없습니다.")));
    }
}
