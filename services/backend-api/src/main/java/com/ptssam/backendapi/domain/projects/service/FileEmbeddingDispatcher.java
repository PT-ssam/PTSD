package com.ptssam.backendapi.domain.projects.service;

import com.fasterxml.jackson.annotation.JsonInclude;
import com.ptssam.backendapi.domain.projects.dto.DocumentJobResult;
import com.ptssam.backendapi.domain.projects.entity.DocumentJobStatus;
import com.ptssam.backendapi.domain.projects.repository.FileEmbeddingJobRepository;
import com.ptssam.backendapi.domain.projects.repository.FileEmbeddingJobRepository.EmbeddingDispatch;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.scheduling.annotation.EnableScheduling;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;
import org.springframework.util.Assert;
import org.springframework.web.reactive.function.client.WebClient;
import org.springframework.web.reactive.function.client.WebClientRequestException;
import org.springframework.web.reactive.function.client.WebClientResponseException;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

import java.net.URI;
import java.time.Duration;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.TimeoutException;

@Slf4j
@Component
@EnableScheduling
@ConditionalOnProperty(prefix = "app.file-embedding.dispatch", name = "enabled", havingValue = "true")
public class FileEmbeddingDispatcher {
    private static final String ENDPOINT = "/internal/file-embedding-jobs";
    private static final int BATCH_SIZE = 4;
    private static final Duration HTTP_TIMEOUT = Duration.ofSeconds(3);
    private static final Duration LEASE = Duration.ofSeconds(15);
    private static final List<Duration> RETRY_DELAYS = List.of(
            Duration.ofSeconds(2), Duration.ofSeconds(5), Duration.ofSeconds(15));
    private static final int MAX_ATTEMPTS = RETRY_DELAYS.size() + 1;

    private final FileEmbeddingJobRepository jobs;
    private final DocumentJobService results;
    private final WebClient ai;

    public FileEmbeddingDispatcher(FileEmbeddingJobRepository jobs, DocumentJobService results,
                                   @Value("${app.ws.ai-url}") URI aiUrl,
                                   @Value("${app.document-jobs.dispatch.token}") String token) {
        Assert.hasText(token, "파일 임베딩 전송 토큰이 필요합니다.");
        this.jobs = jobs;
        this.results = results;
        this.ai = DocumentJobDispatcher.createAiClient(aiUrl, token);
    }

    @Scheduled(fixedDelay = 1000)
    public Mono<Void> runDueJobs() {
        return Mono.whenDelayError(dispatchDueJobs(), reconcileDueJobs());
    }

    public Mono<Void> dispatchDueJobs() {
        return Mono.defer(() -> jobs.claimDue(BATCH_SIZE, MAX_ATTEMPTS, LEASE)
                .collectList().flatMapMany(Flux::fromIterable)
                .flatMap(job -> dispatch(job).onErrorResume(error -> logFailure(job, error)), BATCH_SIZE).then());
    }

    public Mono<Void> reconcileDueJobs() {
        return Mono.defer(() -> jobs.claimResultLookups(BATCH_SIZE, MAX_ATTEMPTS, LEASE)
                .collectList().flatMapMany(Flux::fromIterable)
                .flatMap(job -> lookup(job).onErrorResume(error -> logFailure(job, error)), BATCH_SIZE).then());
    }

    private Mono<Void> dispatch(EmbeddingDispatch job) {
        var claim = job.claim();
        var request = new Request(claim.jobId(), Long.toString(job.projectId()), Long.toString(job.fileId()), job.docJsonKey());
        return ai.post().uri(ENDPOINT).bodyValue(request)
                .exchangeToMono(response -> Mono.just(response.statusCode().value()))
                .timeout(HTTP_TIMEOUT)
                .onErrorReturn(WebClientRequestException.class, 0)
                .onErrorReturn(TimeoutException.class, 0)
                .flatMap(status -> {
                    if (status == 202) {
                        return jobs.recordAcceptance(claim, true);
                    }
                    log.warn("파일 임베딩 접수 미확인 jobId={} attempt={} httpStatus={}",
                            claim.jobId(), claim.attempt(), status);
                    // 이전 요청이 접수됐을 수 있으므로 첫 요청에서 명시적으로 거절된 경우만 종료한다.
                    if (claim.attempt() == 1 && permanentRejection(status)) {
                        return jobs.recordAcceptance(claim, false);
                    }
                    if (claim.attempt() < MAX_ATTEMPTS) {
                        return jobs.scheduleRetry(claim, RETRY_DELAYS.get(claim.attempt() - 1));
                    }
                    return Mono.empty();
                }).then();
    }

    private static boolean permanentRejection(int status) {
        return switch (status) {
            case 400, 401, 403, 409, 413, 415, 422 -> true;
            default -> false;
        };
    }

    private Mono<Void> lookup(EmbeddingDispatch job) {
        return ai.get().uri(ENDPOINT + "/{jobId}", job.claim().jobId())
                .exchangeToMono(response -> {
                    if (response.statusCode().value() == 200) {
                        return response.bodyToMono(Lookup.class)
                                .switchIfEmpty(Mono.error(new IllegalStateException("빈 임베딩 조회 응답")));
                    }
                    return response.createError();
                })
                .timeout(HTTP_TIMEOUT)
                .onErrorResume(WebClientResponseException.NotFound.class, missing -> {
                    var body = missing.getResponseBodyAs(MissingResponse.class);
                    if (body != null && body.error() != null && "JOB_NOT_FOUND".equals(body.error().code())) {
                        Mono<Void> recovery = job.processing() ? results.applyFileEmbeddingResult(job,
                                new DocumentJobResult(DocumentJobStatus.FAILED, "AI_JOB_LOST")) : dispatch(job);
                        return recovery.then(Mono.empty());
                    }
                    return logFailure(job, missing).then(Mono.empty());
                })
                .flatMap(result -> applyLookup(job, result));
    }

    private Mono<Void> applyLookup(EmbeddingDispatch job, Lookup result) {
        if (!job.claim().jobId().equals(result.jobId()) || !Long.toString(job.projectId()).equals(result.projectId())
                || !Long.toString(job.fileId()).equals(result.fileId())) {
            return Mono.error(new IllegalArgumentException("AI 임베딩 조회 응답의 식별자가 일치하지 않습니다."));
        }
        if (("QUEUED".equals(result.status()) || "RUNNING".equals(result.status())) && result.errorCode() == null) {
            return job.processing() ? Mono.empty() : jobs.recordAcceptance(job.claim(), true).then();
        }
        DocumentJobResult terminal = DocumentJobResult.fromJson(result.status(), result.errorCode());
        return results.applyFileEmbeddingResult(job, terminal);
    }

    private Mono<Void> logFailure(EmbeddingDispatch job, Throwable error) {
        log.warn("파일 임베딩 작업 상태 미확인 jobId={}", job.claim().jobId(), error);
        return Mono.empty();
    }

    private record Request(UUID jobId, String projectId, String fileId,
                           @JsonInclude(JsonInclude.Include.NON_NULL) String docJsonKey) {}
    private record Lookup(UUID jobId, String projectId, String fileId, String status, String errorCode) {}
    private record MissingResponse(ApiError error) {}
    private record ApiError(String code) {}
}
