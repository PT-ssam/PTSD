package com.ptssam.backendapi.domain.sessions.service;

import com.ptssam.backendapi.domain.projects.service.DocumentJobDispatcher;
import com.ptssam.backendapi.domain.sessions.dto.EvaluationJobClaim;
import com.ptssam.backendapi.domain.sessions.dto.EvaluationJobRequest;
import com.ptssam.backendapi.domain.sessions.repository.EvaluationJobRepository;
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
import java.util.concurrent.TimeoutException;

@Slf4j
@Component
@EnableScheduling
@ConditionalOnProperty(prefix = "app.evaluation-jobs.dispatch", name = "enabled", havingValue = "true")
public class EvaluationJobDispatcher {
    private static final int CONCURRENCY = 4;
    private static final Duration LEASE = Duration.ofSeconds(15);
    static final Duration ACTIVE_LOOKUP_DELAY = Duration.ofSeconds(15);
    static final Duration UNCERTAIN_LOOKUP_DELAY = Duration.ofMinutes(1);
    private static final String DISPATCH_REJECTED = "AI_DISPATCH_REJECTED";
    private static final List<Duration> RETRY_DELAYS = List.of(
            Duration.ofSeconds(10), Duration.ofSeconds(30), Duration.ofSeconds(60));
    static final int MAX_DISPATCH_ATTEMPTS = RETRY_DELAYS.size() + 1;

    private final EvaluationJobRepository jobs;
    private final WebClient ai;

    public EvaluationJobDispatcher(EvaluationJobRepository jobs, @Value("${app.ws.ai-url}") URI aiUrl,
                                   @Value("${app.document-jobs.dispatch.token}") String token) {
        Assert.hasText(token, "평가 작업 전송 토큰이 필요합니다.");
        this.jobs = jobs;
        this.ai = DocumentJobDispatcher.createAiClient(aiUrl, token);
    }

    @Scheduled(fixedDelay = 1000)
    public Mono<Void> runDueJobs() {
        return Mono.defer(() -> jobs.claimDue(CONCURRENCY, MAX_DISPATCH_ATTEMPTS, LEASE)
                .collectList().flatMapMany(Flux::fromIterable)
                .flatMap(claim -> dispatch(claim).onErrorResume(error -> {
                    log.error("평가 작업 전송 결과 반영 실패 jobId={}", claim.jobId(), error);
                    return Mono.empty();
                }), CONCURRENCY).then());
    }

    private Mono<Long> dispatch(EvaluationJobClaim claim) {
        return post(claim).flatMap(status -> recordOutcome(claim, status));
    }

    Mono<Void> resendMissing(EvaluationJobClaim claim) {
        return jobs.reserveResend(claim).flatMap(dispatchAttempts -> {
            var reserved = new EvaluationJobClaim(claim.jobId(), claim.sessionId(), claim.projectId(), claim.mode(),
                    claim.attemptNo(), dispatchAttempts, claim.leaseUntil());
            return post(reserved).flatMap(status -> switch (status) {
                case 202 -> jobs.markFound(reserved, null, null);
                case 422 -> jobs.reject(reserved, DISPATCH_REJECTED).then();
                // 접수 여부가 불명확하면 다음 GET에서 다시 확인한다.
                default -> Mono.empty();
            });
        }).then();
    }

    private Mono<Integer> post(EvaluationJobClaim claim) {
        // AI는 회차 ID로 실제 참가자와 답변을 조회한다. 전송 재시도에서도 같은 본문을 사용한다.
        var request = new EvaluationJobRequest(claim.jobId(), claim.attemptNo(), Long.toString(claim.sessionId()),
                Long.toString(claim.projectId()), claim.mode());
        return ai.post().uri("/internal/evaluation-jobs").bodyValue(request)
                .exchangeToMono(response -> Mono.just(response.statusCode().value()))
                .timeout(Duration.ofSeconds(3))
                .onErrorReturn(WebClientRequestException.class, 0)
                .onErrorReturn(TimeoutException.class, 0);
    }

    private Mono<Long> recordOutcome(EvaluationJobClaim claim, int status) {
        if (status == 202) {
            return jobs.accept(claim, ACTIVE_LOOKUP_DELAY);
        }
        log.warn("평가 작업 접수 미확인 jobId={} dispatchAttempt={} httpStatus={}",
                claim.jobId(), claim.dispatchAttempts(), status);
        // 첫 422만 본문 거절로 확정한다. 인증·라우팅 오류와 늦은 422는 작업을 보존한다.
        if (claim.dispatchAttempts() == 1 && status == 422) {
            return jobs.reject(claim, DISPATCH_REJECTED);
        }
        int delayIndex = claim.dispatchAttempts() - 1;
        // 마지막 응답도 유실될 수 있으므로 PENDING을 유지해 결과 조회에서 복구한다.
        return jobs.scheduleRetry(claim, delayIndex < RETRY_DELAYS.size() ? RETRY_DELAYS.get(delayIndex) : UNCERTAIN_LOOKUP_DELAY);
    }
}
