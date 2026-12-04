package com.ptssam.backendapi.domain.sessions.service;

import com.ptssam.backendapi.domain.projects.service.DocumentJobDispatcher;
import com.ptssam.backendapi.domain.sessions.dto.EvaluationJobClaim;
import com.ptssam.backendapi.domain.sessions.repository.EvaluationJobRepository;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.http.ResponseEntity;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;
import org.springframework.util.unit.DataSize;
import org.springframework.web.reactive.function.client.WebClient;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;
import tools.jackson.databind.JsonNode;

import java.net.URI;
import java.time.Duration;
import java.time.OffsetDateTime;
import java.util.Optional;
import java.util.Set;

@Slf4j
@Component
@ConditionalOnProperty(prefix = "app.evaluation-jobs.dispatch", name = "enabled", havingValue = "true")
public class EvaluationJobReconciler {
    private static final int CONCURRENCY = 4;
    private static final Set<String> LOOKUP_STATUSES = Set.of("QUEUED", "RUNNING", "SUCCEEDED", "FAILED");
    private final EvaluationJobRepository jobs;
    private final EvaluationJobResultService results;
    private final EvaluationJobDispatcher dispatcher;
    private final WebClient ai;

    public EvaluationJobReconciler(EvaluationJobRepository jobs, EvaluationJobResultService results,
                                   EvaluationJobDispatcher dispatcher, @Value("${app.ws.ai-url}") URI aiUrl,
                                   @Value("${app.document-jobs.dispatch.token}") String token) {
        this.jobs = jobs;
        this.results = results;
        this.dispatcher = dispatcher;
        this.ai = DocumentJobDispatcher.createAiClient(aiUrl, token, DataSize.ofMegabytes(2));
    }

    @Scheduled(fixedDelay = 5000)
    public Mono<Void> recover() {
        return Mono.defer(() -> jobs.claimLookups(CONCURRENCY, EvaluationJobDispatcher.MAX_DISPATCH_ATTEMPTS,
                        EvaluationJobDispatcher.ACTIVE_LOOKUP_DELAY, EvaluationJobDispatcher.UNCERTAIN_LOOKUP_DELAY)
                .collectList().flatMapMany(Flux::fromIterable)
                .flatMap(claim -> lookup(claim).onErrorResume(error -> {
                    log.warn("평가 작업 조회 실패 jobId={} exception={}", claim.jobId(), error.getClass().getSimpleName());
                    return Mono.empty();
                }), CONCURRENCY).then());
    }

    private Mono<Void> lookup(EvaluationJobClaim claim) {
        return fetch(claim, true).flatMap(response -> {
            JsonNode body = readBody(response);
            if (response.getStatusCode().value() == 404) {
                return isJobNotFound(body) ? resolveMissingAttempt(claim) : Mono.empty();
            }
            int attempt = readAttempt(claim, body);
            if (attempt != claim.attemptNo()) {
                return Mono.error(new IllegalStateException("AI 평가 조회 시도 번호가 일치하지 않습니다."));
            }
            return applyLookup(claim, body, readStatus(body));
        });
    }

    // AI는 해당 시도가 없을 때도 404를 반환하므로 작업 자체가 없는지 먼저 확인한다.
    private Mono<Void> resolveMissingAttempt(EvaluationJobClaim claim) {
        return fetch(claim, false).flatMap(response -> {
            JsonNode body = readBody(response);
            if (response.getStatusCode().value() == 404) {
                return isJobNotFound(body) ? dispatcher.resendMissing(claim) : Mono.empty();
            }
            int latestAttempt = readAttempt(claim, body);
            String status = readStatus(body);
            if (latestAttempt < claim.attemptNo()) {
                return dispatcher.resendMissing(claim);
            }
            if (latestAttempt > claim.attemptNo()) {
                log.warn("AI 평가 시도 충돌 jobId={} beAttempt={} aiAttempt={}",
                        claim.jobId(), claim.attemptNo(), latestAttempt);
                return jobs.reject(claim, "AI_ATTEMPT_MISMATCH").then();
            }
            // 두 조회 사이에 같은 시도가 접수된 경우 그 상태를 바로 사용한다.
            return applyLookup(claim, body, status);
        });
    }

    private Mono<ResponseEntity<byte[]>> fetch(EvaluationJobClaim claim, boolean scopedToAttempt) {
        return ai.get().uri(builder -> builder.path("/internal/evaluation-jobs/{jobId}")
                        .queryParamIfPresent("attemptNo", scopedToAttempt ? Optional.of(claim.attemptNo()) : Optional.empty())
                        .build(claim.jobId()))
                .exchangeToMono(response -> {
                    int status = response.statusCode().value();
                    if (status == 200 || status == 404) {
                        return response.toEntity(byte[].class);
                    }
                    log.warn("AI 평가 조회 응답 jobId={} httpStatus={}", claim.jobId(), status);
                    return Mono.empty();
                }).timeout(Duration.ofSeconds(3));
    }

    private JsonNode readBody(ResponseEntity<byte[]> response) {
        if (response.getBody() == null) {
            throw new IllegalStateException("빈 평가 조회 응답");
        }
        return results.readResult(response.getBody());
    }

    private static boolean isJobNotFound(JsonNode body) {
        JsonNode code = body.path("error").path("code");
        return code.isString() && "JOB_NOT_FOUND".equals(code.asString());
    }

    private static int readAttempt(EvaluationJobClaim claim, JsonNode body) {
        var replyAttempt = body.path("attemptNo");
        if (!claim.jobId().toString().equals(body.path("jobId").asString())
                || !replyAttempt.isIntegralNumber() || !replyAttempt.canConvertToInt() || replyAttempt.asInt() < 1) {
            throw new IllegalStateException("AI 평가 조회 식별자가 일치하지 않습니다.");
        }
        return replyAttempt.asInt();
    }

    private static String readStatus(JsonNode body) {
        JsonNode status = body.path("status");
        if (!status.isString() || !LOOKUP_STATUSES.contains(status.asString())) {
            throw new IllegalStateException("알 수 없는 AI 평가 작업 상태");
        }
        return status.asString();
    }

    private Mono<Void> applyLookup(EvaluationJobClaim claim, JsonNode body, String status) {
        Integer percent = readProgress(body.path("progress"));
        return switch (status) {
            case "QUEUED", "RUNNING" -> jobs.markFound(claim, readHeartbeat(body.path("heartbeatAt")), percent);
            case "SUCCEEDED" -> results.applyRecovered(claim, body).onErrorResume(error -> percent == null
                    ? Mono.error(error)
                    : jobs.markFound(claim, null, percent).onErrorComplete().then(Mono.error(error)));
            case "FAILED" -> results.applyRecovered(claim, body);
            default -> Mono.error(new IllegalStateException("알 수 없는 AI 평가 작업 상태"));
        };
    }

    private static Integer readProgress(JsonNode progress) {
        JsonNode percent = progress.path("percent");
        if (percent.isIntegralNumber() && percent.canConvertToInt()
                && percent.asInt() >= 0 && percent.asInt() <= 100) {
            return Math.min(99, percent.asInt());
        }
        JsonNode done = progress.path("done");
        JsonNode total = progress.path("total");
        if (!done.isIntegralNumber() || !done.canConvertToInt() || !total.isIntegralNumber() || !total.canConvertToInt()) {
            return null;
        }
        int completed = done.asInt();
        int count = total.asInt();
        if (count <= 0 || completed < 0 || completed > count) {
            return null;
        }
        return (int) Math.min(99, 100L * completed / count);
    }

    private static OffsetDateTime readHeartbeat(JsonNode heartbeat) {
        return heartbeat.isMissingNode() || heartbeat.isNull() ? null : OffsetDateTime.parse(heartbeat.asString());
    }
}
