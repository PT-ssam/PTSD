package com.ptssam.backendapi.domain.projects.service;

import com.ptssam.backendapi.domain.projects.dto.DocumentJobDispatch;
import com.ptssam.backendapi.domain.projects.dto.DocumentJobResult;
import com.ptssam.backendapi.domain.projects.entity.DocumentJobStatus;
import com.ptssam.backendapi.domain.projects.repository.DocumentJobRepository;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.boot.context.properties.EnableConfigurationProperties;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.client.reactive.ReactorClientHttpConnector;
import org.springframework.scheduling.annotation.EnableScheduling;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;
import org.springframework.validation.annotation.Validated;
import org.springframework.web.reactive.function.client.WebClient;
import org.springframework.web.reactive.function.client.WebClientRequestException;
import org.springframework.web.server.ResponseStatusException;
import org.springframework.web.util.UriComponentsBuilder;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;
import reactor.netty.http.client.HttpClient;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.ObjectMapper;

import java.net.URI;
import java.time.Duration;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.TimeoutException;

@Slf4j
@Component
@EnableScheduling
@EnableConfigurationProperties(DocumentJobDispatcher.DispatchProperties.class)
@ConditionalOnProperty(prefix = "app.document-jobs.dispatch", name = "enabled", havingValue = "true")
public class DocumentJobDispatcher {
    private static final String DOCUMENT_JOBS = "/internal/document-jobs";
    private static final int BATCH_SIZE = 4;
    private static final Duration REQUEST_TIMEOUT = Duration.ofSeconds(3);
    private static final Duration LEASE = Duration.ofSeconds(15);
    private static final List<Duration> RETRY_DELAYS = List.of(
            Duration.ofSeconds(2), Duration.ofSeconds(5), Duration.ofSeconds(15));
    private static final int MAX_ATTEMPTS = RETRY_DELAYS.size() + 1;
    private static final String REJECTED = "AI_DISPATCH_REJECTED";
    private static final String UNCONFIRMED = "AI_DISPATCH_UNCONFIRMED";

    private final DocumentJobService jobs;
    private final DocumentJobRepository repository;
    private final ObjectMapper mapper;
    private final WebClient ai;
    private final Duration uncertainGrace;
    private final boolean reconcileEnabled;
    private final Duration reconcileInterval;

    public DocumentJobDispatcher(DocumentJobService jobs, DocumentJobRepository repository, ObjectMapper mapper,
                                 @Value("${app.ws.ai-url}") URI aiWebSocketUrl, DispatchProperties properties) {
        this.jobs = jobs;
        this.repository = repository;
        this.mapper = mapper;
        uncertainGrace = properties.uncertainGrace();
        if (uncertainGrace.compareTo(LEASE) < 0) {
            throw new IllegalArgumentException("app.document-jobs.dispatch.uncertain-grace는 최소 15초여야 합니다.");
        }
        reconcileEnabled = properties.reconcileEnabled();
        reconcileInterval = properties.reconcileInterval();
        if (reconcileInterval.compareTo(REQUEST_TIMEOUT) <= 0) {
            throw new IllegalArgumentException("app.document-jobs.dispatch.reconcile-interval은 3초보다 길어야 합니다.");
        }
        // HTTP 클라이언트의 자체 재전송을 끄고 모든 시도를 DB에서 관리한다.
        ai = WebClient.builder().baseUrl(toHttpBaseUrl(aiWebSocketUrl))
                .clientConnector(new ReactorClientHttpConnector(HttpClient.create().disableRetry(true)))
                .defaultHeaders(headers -> headers.setBearerAuth(properties.token()))
                .build();
    }

    // WebSocket 주소에서 호스트와 포트를 가져와 문서 분석 HTTP 요청에 사용한다.
    static String toHttpBaseUrl(URI webSocketUrl) {
        String scheme = webSocketUrl.getScheme();
        String host = webSocketUrl.getHost();
        int port = webSocketUrl.getPort();
        if (host == null || port == 0 || port > 65535
                || !("ws".equalsIgnoreCase(scheme) || "wss".equalsIgnoreCase(scheme))) {
            throw new IllegalArgumentException("app.ws.ai-url은 유효한 WS 또는 WSS 주소여야 합니다.");
        }
        return UriComponentsBuilder.newInstance()
                .scheme("wss".equalsIgnoreCase(scheme) ? "https" : "http")
                .host(host).port(port).build().toUriString();
    }

    // 전송과 결과 조회를 병행하되 이전 배치가 끝나면 다음 주기를 시작한다.
    @Scheduled(fixedDelay = 1000)
    public Mono<Void> runDueJobs() {
        return Mono.whenDelayError(dispatchDueJobs(), reconcileDueJobs());
    }

    public Mono<Void> dispatchDueJobs() {
        return Mono.defer(() -> expireExhaustedJobs()
                .then(jobs.claimDispatches(BATCH_SIZE, MAX_ATTEMPTS, LEASE, uncertainGrace))
                .flatMapMany(Flux::fromIterable)
                .flatMap(job -> dispatch(job).onErrorResume(error -> logFailure(job.jobId(), error)), BATCH_SIZE)
                .then());
    }

    public Mono<Void> reconcileDueJobs() {
        if (!reconcileEnabled) {
            return Mono.empty();
        }
        return Mono.defer(() -> jobs.claimReconciliations(BATCH_SIZE, reconcileInterval)
                .flatMapMany(Flux::fromIterable)
                .flatMap(jobId -> reconcile(jobId)
                        .onErrorResume(error -> {
                            if (error instanceof ResponseStatusException statusError) {
                                log.warn("문서 분석 조회 결과 반영 실패 jobId={} status={}",
                                        jobId, statusError.getStatusCode());
                            } else {
                                log.warn("문서 분석 결과 조회 실패 jobId={} errorType={}",
                                        jobId, error.getClass().getSimpleName());
                            }
                            return Mono.empty();
                        }), BATCH_SIZE)
                .then());
    }

    private Mono<Void> reconcile(UUID jobId) {
        return ai.get().uri(DOCUMENT_JOBS + "/{jobId}", jobId).accept(MediaType.APPLICATION_JSON)
                .exchangeToMono(response -> {
                    if (response.statusCode().value() == 200) {
                        return response.bodyToMono(AiJobResult.class)
                                .switchIfEmpty(Mono.error(new IllegalArgumentException("AI 조회 응답이 비어 있습니다.")));
                    }
                    log.warn("문서 분석 결과 조회 미확인 jobId={} httpStatus={}", jobId, response.statusCode().value());
                    return Mono.empty();
                })
                .timeout(REQUEST_TIMEOUT)
                .flatMap(result -> applyReconciledResult(jobId, result));
    }

    private Mono<Void> applyReconciledResult(UUID jobId, AiJobResult result) {
        if (!jobId.equals(result.jobId())) {
            return Mono.error(new IllegalArgumentException("AI 조회 응답의 jobId가 일치하지 않습니다."));
        }
        return switch (result.status()) {
            case "QUEUED", "RUNNING" -> result.errorCode() == null ? Mono.empty()
                    : Mono.error(new IllegalArgumentException("진행 중인 AI 작업에 오류 코드가 있습니다."));
            case "SUCCEEDED" -> jobs.applyResult(jobId, new DocumentJobResult(DocumentJobStatus.SUCCEEDED, result.errorCode()));
            case "FAILED" -> jobs.applyResult(jobId, new DocumentJobResult(DocumentJobStatus.FAILED, result.errorCode()));
            case null, default -> Mono.error(new IllegalArgumentException("알 수 없는 AI 작업 상태입니다."));
        };
    }

    private Mono<Void> expireExhaustedJobs() {
        return repository.findExhaustedDispatches(MAX_ATTEMPTS, BATCH_SIZE).collectList()
                .flatMapMany(Flux::fromIterable)
                .flatMap(jobId -> jobs.failDispatch(jobId, MAX_ATTEMPTS, UNCONFIRMED, true)
                        .onErrorResume(error -> logFailure(jobId, error)), BATCH_SIZE)
                .then();
    }

    // 같은 jobId와 DB에 저장된 파일 스냅샷을 매 시도에 사용한다.
    private Mono<Void> dispatch(DocumentJobDispatch job) {
        return Mono.defer(() -> {
            var request = new DispatchRequest(job.jobId(), Long.toString(job.projectId()),
                    mapper.readTree(job.filesJson()));
            return ai.post().uri(DOCUMENT_JOBS)
                    .contentType(MediaType.APPLICATION_JSON)
                    .bodyValue(request)
                    .exchangeToMono(response -> Mono.just(response.statusCode().value()))
                    .timeout(REQUEST_TIMEOUT)
                    .onErrorReturn(WebClientRequestException.class, 0)
                    .onErrorReturn(TimeoutException.class, 0)
                    .flatMap(status -> recordOutcome(job, status));
        });
    }

    private Mono<Void> recordOutcome(DocumentJobDispatch job, int status) {
        if (status == HttpStatus.ACCEPTED.value()) {
            return repository.markDispatched(job, reconcileInterval);
        }
        log.warn("문서 분석 전송 접수 미확인 jobId={} attempt={} httpStatus={}",
                job.jobId(), job.attempt(), status == 0 ? "unavailable" : Integer.toString(status));
        // 이후 시도의 4xx는 이전 시도에서 이미 접수됐을 가능성을 지우지 못한다.
        if (job.attempt() == 1 && status >= 400 && status < 500 && status != 408 && status != 429) {
            return jobs.failDispatch(job.jobId(), job.attempt(), REJECTED, false);
        }
        Duration delay = job.attempt() < MAX_ATTEMPTS ? RETRY_DELAYS.get(job.attempt() - 1) : uncertainGrace;
        return repository.scheduleDispatchRetry(job, delay);
    }

    private Mono<Void> logFailure(UUID jobId, Throwable error) {
        log.error("문서 분석 전송 상태 반영 실패 jobId={} errorType={}",
                jobId, error.getClass().getSimpleName());
        return Mono.empty();
    }

    private record DispatchRequest(UUID jobId, String projectId, JsonNode files) {}

    private record AiJobResult(UUID jobId, String status, String errorCode) {}

    @Validated
    @ConfigurationProperties(prefix = "app.document-jobs.dispatch")
    public record DispatchProperties(@NotBlank String token, @NotNull Duration uncertainGrace,
                                     boolean reconcileEnabled, @NotNull Duration reconcileInterval) {}
}
