package com.ptssam.backendapi.domain.internal.controller;

import com.ptssam.backendapi.domain.projects.dto.DocumentJobResult;
import com.ptssam.backendapi.domain.projects.service.DocumentJobService;
import com.ptssam.backendapi.global.web.ApiPaths;
import jakarta.validation.Valid;
import lombok.RequiredArgsConstructor;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;
import reactor.core.publisher.Mono;

import java.util.UUID;

@RestController
@RequiredArgsConstructor
@RequestMapping(ApiPaths.INTERNAL)
public class InternalController {

    private final DocumentJobService documentJobService;

    // 워커가 확정한 분석 결과를 작업 ID로 받아 반영한다.
    @PostMapping(ApiPaths.DOCUMENT_JOB_RESULT)
    public Mono<ResponseEntity<Void>> result(@PathVariable("jobId") UUID jobId,
                                             @Valid @RequestBody DocumentJobResult request) {
        return documentJobService.applyResult(jobId, request).thenReturn(ResponseEntity.noContent().build());
    }
}
