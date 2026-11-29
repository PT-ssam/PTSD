package com.ptssam.backendapi.domain.personas.service;

import com.ptssam.backendapi.domain.personas.dto.PersonaGenerationResult;
import com.ptssam.backendapi.domain.personas.repository.PersonaDispatchRepository;
import com.ptssam.backendapi.domain.personas.repository.PersonaDispatchRepository.Lookup;
import com.ptssam.backendapi.domain.personas.repository.PersonaDispatchRepository.Claim;
import com.ptssam.backendapi.domain.projects.service.DocumentJobDispatcher;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.http.MediaType;
import org.springframework.scheduling.annotation.EnableScheduling;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;
import org.springframework.util.Assert;
import org.springframework.util.unit.DataSize;
import org.springframework.web.reactive.function.client.WebClient;
import org.springframework.web.reactive.function.client.WebClientRequestException;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;
import tools.jackson.databind.JsonNode;

import java.net.URI;
import java.time.Duration;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.TimeoutException;

@Component
@EnableScheduling
@Slf4j
@ConditionalOnProperty(name = "app.persona-jobs.dispatch.enabled", havingValue = "true")
public class PersonaDispatcher {
    private static final int BATCH_SIZE = 4;
    private static final List<Duration> DELAYS = List.of(Duration.ofSeconds(2), Duration.ofSeconds(5), Duration.ofSeconds(15));
    private final PersonaDispatchRepository jobs;
    private static final int MAX_SENDS = DELAYS.size() + 1;
    private static final Duration LEASE = Duration.ofSeconds(15);
    private static final Duration TIMEOUT = Duration.ofSeconds(3);
    private static final Duration REJECTION_RETRY = Duration.ofSeconds(15);
    private static final String JOBS_PATH = "/internal/persona-generation-jobs";
    private final WebClient ai;
    private final PersonaResultService results;
    private final Duration grace;
    private final Duration interval;

    public PersonaDispatcher(PersonaDispatchRepository jobs, PersonaResultService results, @Value("${app.ws.ai-url}") URI url,
                             @Value("${app.document-jobs.dispatch.token}") String token,
                             @Value("${app.document-jobs.dispatch.uncertain-grace}") Duration grace,
                             @Value("${app.document-jobs.dispatch.reconcile-interval}") Duration interval,
                             @Value("${spring.http.codecs.max-in-memory-size}") String responseBufferSize) {
        Assert.isTrue(grace.compareTo(LEASE) >= 0, "마지막 전송 대기 시간은 선점 시간 이상이어야 합니다.");
        Assert.isTrue(interval.compareTo(TIMEOUT) > 0, "복구 주기는 AI 조회 제한보다 길어야 합니다.");
        this.results = results;
        this.grace = grace;
        this.interval = interval;
        Assert.hasText(token, "페르소나 생성 전송 토큰이 필요합니다.");
        this.jobs = jobs;
        // GET 복구에도 콜백과 같은 HTTP 코덱 한도를 적용한다.
        this.ai = DocumentJobDispatcher.createAiClient(url, token, DataSize.parse(responseBufferSize));
    }

    // 선점 쿼리가 끝난 후 AI에 보낸다. HTTP 대기 중에는 DB 잠금을 유지하지 않는다.
    @Scheduled(fixedDelay = 1000)
    public Mono<Void> runDueJobs() {
        return Mono.whenDelayError(dispatchDueJobs(), recoverDueJobs(), recoverRejections());
    }

    // 새 전송이나 AI GET이 실패해도 DB에 저장된 거절은 독립적으로 복구한다.
    private Mono<Void> recoverRejections() {
        return Mono.defer(() -> jobs.findDueRejections(BATCH_SIZE).collectList()
                .flatMapMany(Flux::fromIterable).flatMap(this::finishRejection, BATCH_SIZE).then());
    }

    private Mono<Void> finishRejection(Lookup lookup) {
        return results.applyDispatchRejection(lookup.jobId(), lookup.attemptNo()).onErrorResume(error -> {
            log.warn("페르소나 접수 거절 반영 실패 jobId={}", lookup.jobId(), error);
            return jobs.retryRejectionAfter(lookup, REJECTION_RETRY).onErrorResume(retryError -> {
                log.warn("페르소나 접수 거절 재시도 예약 실패 jobId={}", lookup.jobId(), retryError);
                return Mono.empty();
            });
        });
    }

    private Mono<Void> dispatchDueJobs() {
        return Mono.defer(() -> jobs.claimDue(BATCH_SIZE, MAX_SENDS, LEASE, grace)
                .collectList().flatMapMany(Flux::fromIterable)
                .flatMap(claim -> send(claim).onErrorResume(error -> {
                    log.error("페르소나 전송 결과 반영 실패 jobId={}", claim.jobId(), error);
                    return Mono.empty();
                }), BATCH_SIZE).then());
    }

    private Mono<Void> send(Claim claim) {
        return ai.post().uri(JOBS_PATH).contentType(MediaType.APPLICATION_JSON)
                .bodyValue(claim.body()).exchangeToMono(response -> Mono.just(response.statusCode().value()))
                .timeout(TIMEOUT)
                .onErrorReturn(WebClientRequestException.class, 0)
                .onErrorReturn(TimeoutException.class, 0)
                .flatMap(status -> {
                    if (status == 202) return jobs.accepted(claim, interval);
                    log.warn("페르소나 접수 미확인 jobId={} attemptNo={} dispatchNo={} httpStatus={}",
                            claim.jobId(), claim.attemptNo(), claim.dispatchNo(), status);
                    // 재전송의 거절은 앞선 요청의 접수 여부를 확정하지 못한다.
                    if (claim.dispatchNo() == 1 && status >= 400 && status < 500 && status != 408 && status != 429) {
                        return jobs.recordRejection(claim).filter(Boolean.TRUE::equals)
                                .flatMap(recorded -> finishRejection(new Lookup(claim.jobId(), claim.attemptNo())));
                    }
                    if (claim.dispatchNo() > DELAYS.size()) return Mono.empty();
                    return jobs.retryAfter(claim, DELAYS.get(claim.dispatchNo() - 1));
                });
    }

    // GET 오류나 미확인 응답은 예약된 다음 조회로 넘긴다. 완료 결과는 콜백과 같은 트랜잭션으로 반영한다.
    private Mono<Void> recoverDueJobs() {
        return Mono.defer(() -> jobs.claimLookups(BATCH_SIZE, MAX_SENDS, interval).collectList()
                .flatMapMany(Flux::fromIterable)
                .flatMap(lookup -> recover(lookup).onErrorResume(error -> {
                    log.warn("페르소나 결과 조회 미확인 jobId={} attemptNo={} error={}",
                            lookup.jobId(), lookup.attemptNo(), error.getClass().getSimpleName());
                    return Mono.empty();
                }), BATCH_SIZE).then());
    }

    private Mono<Void> recover(Lookup lookup) {
        return ai.get().uri(JOBS_PATH + "/{id}?attemptNo={attempt}", lookup.jobId(), lookup.attemptNo())
                .accept(MediaType.APPLICATION_JSON)
                .exchangeToMono(response -> {
                    if (response.statusCode().value() == 200) {
                        return response.bodyToMono(AiStatus.class).switchIfEmpty(Mono.defer(() -> {
                            log.warn("페르소나 상태 조회 응답 본문 없음 jobId={} attemptNo={}", lookup.jobId(), lookup.attemptNo());
                            return Mono.empty();
                        }));
                    }
                    if (response.statusCode().value() == 404) {
                        // AI가 현재 시도의 미존재를 확인했다. 성공 콜백과 동일한 작업 잠금으로 반영한다.
                        return response.bodyToMono(JsonNode.class)
                                .filter(body -> "JOB_NOT_FOUND".equals(body.path("error").path("code").asString()))
                                .map(body -> new AiStatus(lookup.jobId(), lookup.attemptNo(), "FAILED",
                                        null, null, "AI_JOB_LOST"));
                    }
                    log.warn("페르소나 결과 조회 미확인 jobId={} httpStatus={}", lookup.jobId(), response.statusCode().value());
                    return Mono.empty();
                }).timeout(TIMEOUT).flatMap(result -> {
                    if (!lookup.jobId().equals(result.jobId()) || lookup.attemptNo() != result.attemptNo()) {
                        return Mono.error(new IllegalArgumentException("조회 응답의 작업 또는 시도가 일치하지 않습니다."));
                    }
                    if ("QUEUED".equals(result.status()) || "RUNNING".equals(result.status())) {
                        if (result.errorCode() != null || result.personas() != null || result.basePromptVersion() != null) {
                            return Mono.error(new IllegalArgumentException("진행 중인 작업에 종료 결과가 포함되었습니다."));
                        }
                        return jobs.confirmRunning(lookup, MAX_SENDS);
                    }
                    return results.apply(lookup.jobId(), new PersonaGenerationResult(result.attemptNo(), result.status(),
                            result.basePromptVersion(), result.personas(), result.errorCode()));
                });
    }

    private record AiStatus(UUID jobId, int attemptNo, String status, String basePromptVersion,
                            List<PersonaGenerationResult.Member> personas, String errorCode) {}
}
