package com.ptssam.backendapi.domain.projects.service;

import com.ptssam.backendapi.domain.projects.dto.DocumentJobClaim;
import com.ptssam.backendapi.domain.projects.dto.FileParsingDispatch;
import com.ptssam.backendapi.domain.projects.repository.FileParsingJobRepository;
import com.fasterxml.jackson.annotation.JsonInclude;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.scheduling.annotation.EnableScheduling;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;
import org.springframework.util.Assert;
import org.springframework.web.reactive.function.client.WebClient;
import org.springframework.web.reactive.function.client.WebClientRequestException;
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
@ConditionalOnProperty(prefix = "app.file-parsing.dispatch", name = "enabled", havingValue = "true")
public class FileParsingDispatcher {
    private static final int CONCURRENCY = 4;
    private static final List<Duration> RETRY_DELAYS = List.of(
            Duration.ofSeconds(2), Duration.ofSeconds(5), Duration.ofSeconds(15));
    static final int MAX_ATTEMPTS = RETRY_DELAYS.size() + 1;
    private final FileParsingJobRepository jobs;
    private final WebClient ai;

    public FileParsingDispatcher(FileParsingJobRepository jobs, @Value("${app.ws.ai-url}") URI aiUrl,
                                 @Value("${app.document-jobs.dispatch.token}") String token) {
        Assert.hasText(token, "파일 파싱 전송 토큰이 필요합니다.");
        this.jobs = jobs;
        this.ai = DocumentJobDispatcher.createAiClient(aiUrl, token);
    }

    // DB 선점 결과를 모두 받은 뒤 HTTP를 시작한다. 한 파일의 오류는 다른 파일에 전파하지 않는다.
    @Scheduled(fixedDelay = 1000)
    public Mono<Void> runDueJobs() {
        return Mono.defer(() -> jobs.claimDue(CONCURRENCY, MAX_ATTEMPTS, Duration.ofSeconds(15))
                .collectList().flatMapMany(Flux::fromIterable)
                .flatMap(file -> dispatch(file, false).onErrorResume(error -> {
                    log.error("파일 파싱 전송 결과 반영 실패 jobId={}", file.claim().jobId(), error);
                    return Mono.empty();
                }), CONCURRENCY).then());
    }

    // AI가 JOB_NOT_FOUND로 미접수를 확인한 뒤 같은 ID와 원본 정보를 다시 보낸다.
    Mono<Void> resendMissing(FileParsingDispatch file) {
        return dispatch(file, true);
    }

    private Mono<Void> dispatch(FileParsingDispatch file, boolean confirmedMissing) {
        var claim = file.claim();
        var request = new Request(claim.jobId(), Long.toString(file.projectId()), Long.toString(file.fileId()),
                file.fileType(), file.storageKey(), file.docJsonKey());
        return ai.post().uri("/internal/file-parsing-jobs").bodyValue(request)
                .exchangeToMono(response -> Mono.just(response.statusCode().value()))
                .timeout(Duration.ofSeconds(3))
                .onErrorReturn(WebClientRequestException.class, 0)
                .onErrorReturn(TimeoutException.class, 0)
                .flatMap(status -> recordOutcome(claim, status, confirmedMissing)).then();
    }

    private Mono<Long> recordOutcome(DocumentJobClaim claim, int status, boolean confirmedMissing) {
        if (status == 202) {
            return jobs.recordAcceptance(claim, true);
        }
        log.warn("파일 파싱 접수 미확인 jobId={} attempt={} httpStatus={}", claim.jobId(), claim.attempt(), status);
        boolean firstRequestRejected = claim.attempt() == 1 && status >= 400 && status < 500 && status != 408 && status != 429;
        if (firstRequestRejected || (confirmedMissing && status == 422)) {
            return jobs.recordAcceptance(claim, false);
        }
        // 마지막 응답이 유실돼도 AI에서 이미 처리 중일 수 있어 PENDING으로 보존한다.
        if (claim.attempt() > RETRY_DELAYS.size()) {
            return Mono.empty();
        }
        return jobs.scheduleRetry(claim, RETRY_DELAYS.get(claim.attempt() - 1));
    }

    private record Request(UUID jobId, String projectId, String fileId, String fileType, String storageKey,
                           @JsonInclude(JsonInclude.Include.NON_NULL) String docJsonKey) {}
}
