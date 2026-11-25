package com.ptssam.backendapi.domain.projects.service;

import com.ptssam.backendapi.domain.projects.repository.FileEmbeddingIndexRepository;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Component;
import reactor.core.publisher.Mono;

import java.util.UUID;

@Component
@RequiredArgsConstructor
public class FileEmbeddingCompletionHook {
    private final FileEmbeddingIndexRepository indexes;

    // 콜백과 상태 조회 복구 모두 이 경로를 타며, 임베딩 성공과 적재 대기를 같이 저장한다.
    public Mono<Void> onFirstSuccess(UUID jobId, long fileId, long projectId) {
        String artifactKey = "projects/%d/files/%d/file-jobs/v1/embeddings/%s.json"
                .formatted(projectId, fileId, jobId);
        return indexes.enqueue(jobId, artifactKey);
    }
}
