package com.ptssam.backendapi.domain.projects.service;

import com.ptssam.backendapi.global.config.FileStoragePaths;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.web.reactive.function.client.WebClient;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Mono;

import java.net.URI;
import java.time.Duration;

@Component
class FileStorageRolloutGate {
    private final WebClient ai;
    private final boolean versionedStorage;

    FileStorageRolloutGate(@Value("${app.ws.ai-url}") URI aiUrl,
                           @Value("${app.document-jobs.dispatch.token}") String token,
                           FileStoragePaths storagePaths) {
        versionedStorage = !storagePaths.prefix().isEmpty();
        ai = versionedStorage ? DocumentJobDispatcher.createAiClient(aiUrl, token) : null;
    }

    // AI API가 새 경로를 받을 수 있을 때만 버전 경로에 원본을 예약한다.
    Mono<Void> verify() {
        if (!versionedStorage) return Mono.empty();
        return ai.get().uri("/internal/file-embedding-jobs/storage-capability")
                .exchangeToMono(response -> Mono.just(response.statusCode().value()))
                .timeout(Duration.ofSeconds(3))
                .onErrorReturn(0)
                .filter(status -> status == 204)
                .switchIfEmpty(Mono.error(new ResponseStatusException(
                        HttpStatus.SERVICE_UNAVAILABLE, "파일 분석 서버 갱신 중입니다. 잠시 후 업로드를 다시 시도해 주세요.")))
                .then();
    }
}
