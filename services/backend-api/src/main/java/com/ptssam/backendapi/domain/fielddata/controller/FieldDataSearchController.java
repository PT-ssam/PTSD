package com.ptssam.backendapi.domain.fielddata.controller;

import com.ptssam.backendapi.domain.fielddata.dto.FieldDataModels.SearchRequest;
import com.ptssam.backendapi.domain.fielddata.dto.FieldDataModels.SearchResponse;
import com.ptssam.backendapi.domain.fielddata.service.FieldDataSearchService;
import com.ptssam.backendapi.global.response.ApiResponse;
import jakarta.validation.Valid;
import lombok.RequiredArgsConstructor;
import org.springframework.http.CacheControl;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import reactor.core.publisher.Mono;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.ObjectMapper;

import java.util.UUID;

@RestController
@RequestMapping("/internal/persona-generation-jobs")
@RequiredArgsConstructor
public class FieldDataSearchController {
    private final FieldDataSearchService searchService;

    private final ObjectMapper objectMapper;

    // 질문 생성 전에 사용자가 이 위원에게 지정한 Q&A를 확인한다.
    @GetMapping("/{jobId}/field-data")
    public Mono<ResponseEntity<ApiResponse<JsonNode>>> selected(
            @PathVariable("jobId") UUID jobId, @RequestParam("attemptNo") int attemptNo,
            @RequestParam("personaId") long personaId) {
        return searchService.findSelected(jobId, attemptNo, personaId)
                .map(objectMapper::readTree)
                .map(result -> ResponseEntity.ok().cacheControl(CacheControl.noStore())
                        .body(ApiResponse.of(HttpStatus.OK, "위원에 연결한 현장데이터를 조회했습니다.", result)));
    }

    // AI 심사위원 생성 작업에 참고할 현장 Q&A를 반환한다.
    @PostMapping("/{jobId}/field-data/search")
    public Mono<ResponseEntity<ApiResponse<SearchResponse>>> search(
            @PathVariable("jobId") UUID jobId, @Valid @RequestBody SearchRequest request) {
        return searchService.search(jobId, request)
                .map(result -> ResponseEntity.ok().cacheControl(CacheControl.noStore())
                        .body(ApiResponse.of(HttpStatus.OK, "현장 질문을 검색했습니다.", result)));
    }
}
