package com.ptssam.backendapi.domain.fielddata.service;

import com.ptssam.backendapi.domain.fielddata.dto.FieldDataModels.SearchRequest;
import com.ptssam.backendapi.domain.fielddata.dto.FieldDataModels.SearchResponse;
import com.ptssam.backendapi.domain.fielddata.repository.FieldDataSearchRepository;
import lombok.RequiredArgsConstructor;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Mono;

import java.util.UUID;

@Service
@RequiredArgsConstructor
public class FieldDataSearchService {
    private final FieldDataSearchRepository repository;

    public Mono<String> findSelected(UUID jobId, int attemptNo, long personaId) {
        if (attemptNo < 1 || personaId < 1) {
            return Mono.error(new ResponseStatusException(HttpStatus.BAD_REQUEST, "유효한 작업 시도와 위원 ID가 필요합니다."));
        }
        return repository.findSelected(jobId, attemptNo, personaId)
                .switchIfEmpty(Mono.error(new ResponseStatusException(
                        HttpStatus.NOT_FOUND, "이 작업에서 사용할 수 있는 현장데이터를 찾을 수 없습니다.")));
    }

    // AI가 만든 질의 벡터로 현재 작업의 위원 분야에 해당하는 현장 질문을 찾는다.
    public Mono<SearchResponse> search(UUID jobId, SearchRequest request) {
        if (!FieldQuestionEmbedding.MODEL.equals(request.model())) {
            return Mono.error(new ResponseStatusException(
                    HttpStatus.BAD_REQUEST, "현장 질문 검색에는 BAAI/bge-m3 모델이 필요합니다."));
        }
        return Mono.fromCallable(() -> FieldQuestionEmbedding.normalizeVector(request.queryEmbedding()))
                .flatMap(vector -> repository.search(jobId, request.attemptNo(), request.personaId(),
                        request.model(), vector))
                .switchIfEmpty(Mono.error(new ResponseStatusException(
                        HttpStatus.NOT_FOUND, "검색 가능한 심사위원 생성 작업을 찾을 수 없습니다.")))
                .map(SearchResponse::new);
    }
}
