package com.ptssam.backendapi.domain.projects.service;

import com.ptssam.backendapi.domain.projects.dto.DocumentJobResult;
import com.ptssam.backendapi.domain.projects.entity.DocumentJobStatus;
import com.ptssam.backendapi.domain.projects.repository.FileParsingJobRepository;
import com.ptssam.backendapi.domain.projects.repository.FileParsingJobRepository.ParsingLookup;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;
import org.springframework.web.reactive.function.client.WebClient;
import org.springframework.web.reactive.function.client.WebClientResponseException;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

import java.net.URI;
import java.time.Duration;
import java.util.UUID;

@Slf4j
@Component
@ConditionalOnProperty(prefix = "app.file-parsing.dispatch", name = "enabled", havingValue = "true")
public class FileParsingResultReconciler {
    private final FileParsingJobRepository jobs;
    private final DocumentJobService results;
    private final WebClient ai;

    public FileParsingResultReconciler(FileParsingJobRepository jobs, DocumentJobService results,
                                       @Value("${app.ws.ai-url}") URI aiUrl,
                                       @Value("${app.document-jobs.dispatch.token}") String token) {
        this.jobs = jobs;
        this.results = results;
        this.ai = DocumentJobDispatcher.createAiClient(aiUrl, token);
    }

    // 콜백이 늦은 파일만 조회한다. 다음 조회 시각을 DB에 예약한 뒤 네트워크 요청을 시작한다.
    @Scheduled(fixedDelay = 5000)
    public Mono<Void> recover() {
        return Mono.defer(() -> jobs.claimResultLookups(4).collectList().flatMapMany(Flux::fromIterable)
                .flatMap(job -> lookup(job).onErrorResume(error -> {
                    if (error instanceof WebClientResponseException http) {
                        log.warn("파일 파싱 결과 조회 실패 jobId={} httpStatus={}", job.jobId(), http.getStatusCode());
                    } else {
                        log.warn("파일 파싱 결과 복구 실패 jobId={}", job.jobId(), error);
                    }
                    return Mono.empty();
                }), 4).then());
    }

    private Mono<Void> lookup(ParsingLookup job) {
        return ai.get().uri("/internal/file-parsing-jobs/{jobId}", job.jobId()).retrieve()
                .bodyToMono(Result.class).timeout(Duration.ofSeconds(3))
                .switchIfEmpty(Mono.error(new IllegalStateException("AI 조회 응답이 비어 있습니다.")))
                .flatMap(result -> {
                    if (!job.jobId().equals(result.jobId()) || !Long.toString(job.projectId()).equals(result.projectId())
                            || !Long.toString(job.fileId()).equals(result.fileId())) {
                        return Mono.error(new IllegalStateException("AI 파일 파싱 작업 식별자가 일치하지 않습니다."));
                    }
                    return switch (result.status()) {
                        case "QUEUED", "RUNNING" -> Mono.empty();
                        case "SUCCEEDED", "FAILED" -> results.applyFileResult(job.jobId(),
                                new DocumentJobResult(DocumentJobStatus.valueOf(result.status()), result.errorCode()));
                        case null, default -> Mono.error(new IllegalArgumentException("알 수 없는 파일 파싱 상태입니다."));
                    };
                });
    }

    private record Result(UUID jobId, String projectId, String fileId, String status, String errorCode) {}
}
