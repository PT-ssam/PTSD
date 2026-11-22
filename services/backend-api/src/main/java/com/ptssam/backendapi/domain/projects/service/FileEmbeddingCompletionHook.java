package com.ptssam.backendapi.domain.projects.service;

import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Component;
import reactor.core.publisher.Mono;

import java.util.UUID;

@Slf4j
@Component
public class FileEmbeddingCompletionHook {
    public Mono<Void> onFirstSuccess(UUID jobId, long fileId, long projectId) {
        return Mono.fromRunnable(() -> log.debug("파일 임베딩 성공 jobId={} fileId={} projectId={}", jobId, fileId, projectId));
    }
}
