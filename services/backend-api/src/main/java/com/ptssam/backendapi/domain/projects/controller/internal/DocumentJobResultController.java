package com.ptssam.backendapi.domain.projects.controller.internal;

import com.ptssam.backendapi.domain.projects.dto.DocumentJobResult;
import com.ptssam.backendapi.domain.projects.service.DocumentJobService;
import jakarta.validation.Valid;
import lombok.RequiredArgsConstructor;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RestController;
import reactor.core.publisher.Mono;

import java.util.UUID;

@RestController
@RequiredArgsConstructor
public class DocumentJobResultController {

    public static final String RESULT_PATH = "/internal/document-jobs/{jobId}/result";

    private final DocumentJobService documentJobService;

    // 워커가 확정한 분석 결과를 작업 ID로 받아 반영한다.
    @PostMapping(RESULT_PATH)
    public Mono<ResponseEntity<Void>> result(@PathVariable("jobId") UUID jobId,
                                             @Valid @RequestBody DocumentJobResult request) {
        return documentJobService.applyResult(jobId, request).thenReturn(ResponseEntity.noContent().build());
    }
}
