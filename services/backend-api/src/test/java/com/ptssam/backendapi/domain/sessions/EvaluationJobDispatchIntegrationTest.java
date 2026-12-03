package com.ptssam.backendapi.domain.sessions;

import com.ptssam.backendapi.domain.sessions.repository.EvaluationJobRepository;
import com.ptssam.backendapi.domain.sessions.service.EvaluationJobDispatcher;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.TestPropertySource;
import reactor.core.publisher.Mono;
import reactor.netty.DisposableServer;
import reactor.netty.http.server.HttpServer;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.ObjectMapper;

import java.net.URI;
import java.time.Duration;
import java.util.Map;
import java.util.Queue;
import java.util.UUID;
import java.util.concurrent.ConcurrentLinkedQueue;
import java.util.concurrent.atomic.AtomicInteger;

import static org.assertj.core.api.Assertions.assertThat;

@SpringBootTest(properties =
        "spring.sql.init.data-locations=classpath:db/local/session-seed.sql")
@ActiveProfiles({"local", "test"})
@TestPropertySource("classpath:application-test.properties")
@DisplayName("[내부통신] 평가 작업 · AI 전송과 재시도")
class EvaluationJobDispatchIntegrationTest {
    private static final Duration TIMEOUT = Duration.ofSeconds(10);
    private static final String TOKEN = "test-evaluation-dispatch";
    private static final String PATH = "/internal/evaluation-jobs";

    @Autowired DatabaseClient database;
    @Autowired EvaluationJobRepository repository;
    @Autowired ObjectMapper mapper;

    private final Queue<JsonNode> requests = new ConcurrentLinkedQueue<>();
    private final Queue<String> authorizations = new ConcurrentLinkedQueue<>();
    private final AtomicInteger responseStatus = new AtomicInteger(202);
    private DisposableServer ai;
    private EvaluationJobDispatcher dispatcher;

    @BeforeEach
    void startAi() {
        database.sql("DELETE FROM evaluation_jobs").fetch().rowsUpdated().block(TIMEOUT);
        ai = HttpServer.create().host("127.0.0.1").port(0).route(routes ->
                routes.post(PATH, (request, response) -> request.receive().aggregate().asString().flatMap(body -> {
                    requests.add(mapper.readTree(body));
                    authorizations.add(request.requestHeaders().get("Authorization", ""));
                    int status = responseStatus.get();
                    if (status == 0) {
                        response.withConnection(connection -> connection.dispose());
                        return Mono.empty();
                    }
                    return response.status(status).send().then();
                }))).bindNow(TIMEOUT);
        dispatcher = new EvaluationJobDispatcher(repository, URI.create("ws://127.0.0.1:" + ai.port() + "/ws"), TOKEN);
    }

    @AfterEach
    void stopAi() {
        if (ai != null) {
            ai.disposeNow(TIMEOUT);
        }
    }

    @Test
    @DisplayName("접수 뒤 작업은 DISPATCHED가 되고 회차는 EVALUATING을 유지한다")
    void dispatchesJobUsingTheSessionIdentity() {
        UUID jobId = queueEvaluation("REAL");
        long sessionId = sessionId(jobId);

        dispatcher.runDueJobs().block(TIMEOUT);

        assertThat(authorizations).containsExactly("Bearer " + TOKEN);
        assertThat(requests).containsExactly(mapper.valueToTree(Map.of("jobId", jobId.toString(), "attemptNo", 1,
                "sessionId", Long.toString(sessionId), "projectId", "1", "mode", "REAL")));
        assertThat(state(jobId)).containsEntry("job_status", "DISPATCHED")
                .containsEntry("session_status", "EVALUATING").containsEntry("dispatch_attempts", 1);
        assertThat(retryDelayIsScheduled(jobId, 15)).isTrue();
    }

    @Test
    @DisplayName("첫 접수 응답이 유실돼도 동일한 작업 ID·시도 번호·본문으로 재전송한다")
    void retriesSameRequestAfterLostAcceptance() {
        UUID jobId = queueEvaluation("PRACTICE");
        responseStatus.set(0);
        dispatcher.runDueJobs().block(TIMEOUT);
        assertThat(state(jobId)).containsEntry("job_status", "PENDING").containsEntry("dispatch_attempts", 1);
        assertThat(retryDelayIsScheduled(jobId, 10)).isTrue();

        makeDue(jobId);
        responseStatus.set(202);
        dispatcher.runDueJobs().block(TIMEOUT);

        assertThat(requests).hasSize(2).allMatch(requests.element()::equals);
        assertThat(state(jobId)).containsEntry("job_status", "DISPATCHED").containsEntry("dispatch_attempts", 2);
    }

    @Test
    @DisplayName("첫 요청 형식이 거절되면 작업과 회차에 실패를 같이 기록한다")
    void rejectsAnInvalidFirstRequest() {
        UUID jobId = queueEvaluation("PRACTICE");
        responseStatus.set(422);

        dispatcher.runDueJobs().block(TIMEOUT);

        assertThat(database.sql("""
                SELECT n.type FROM user_notifications n JOIN evaluation_jobs j ON n.payload->>'sessionId'=j.session_id::text
                WHERE j.job_id=:job
                """).bind("job", jobId).mapValue(String.class).all().collectList().block(TIMEOUT))
                .containsExactly("SESSION_REPORT_FAILED");
        assertThat(state(jobId)).containsEntry("job_status", "FAILED")
                .containsEntry("session_status", "EVALUATION_FAILED")
                .containsEntry("error_code", "AI_DISPATCH_REJECTED").containsEntry("completed", true);
    }

    @ParameterizedTest(name = "첫 HTTP {0} 이후 설정을 복구하면 같은 작업이 접수된다")
    @ValueSource(ints = {401, 403, 404})
    @DisplayName("인증·라우팅 오류는 평가를 실패 처리하지 않는다")
    void retriesAfterConfigurationError(int status) {
        UUID jobId = queueEvaluation("PRACTICE");
        responseStatus.set(status);

        dispatcher.runDueJobs().block(TIMEOUT);

        assertThat(state(jobId)).containsEntry("job_status", "PENDING")
                .containsEntry("session_status", "EVALUATING")
                .containsEntry("dispatch_attempts", 1).containsEntry("completed", false);
        assertThat(retryDelayIsScheduled(jobId, 10)).isTrue();

        makeDue(jobId);
        responseStatus.set(202);
        dispatcher.runDueJobs().block(TIMEOUT);

        assertThat(requests).hasSize(2).allMatch(requests.element()::equals);
        assertThat(state(jobId)).containsEntry("job_status", "DISPATCHED")
                .containsEntry("session_status", "EVALUATING").containsEntry("dispatch_attempts", 2);
    }

    @Test
    @DisplayName("미확인 응답이 네 번이면 조회 대기로 남기고 추가 전송하지 않는다")
    void retainsUncertainJobAfterFourDispatchAttempts() {
        UUID jobId = queueEvaluation("PRACTICE");
        responseStatus.set(503);
        for (int delay : new int[]{10, 30, 60, 60}) {
            makeDue(jobId);
            dispatcher.runDueJobs().block(TIMEOUT);
            assertThat(retryDelayIsScheduled(jobId, delay)).isTrue();
        }
        makeDue(jobId);
        dispatcher.runDueJobs().block(TIMEOUT);

        assertThat(requests).hasSize(4).allMatch(requests.element()::equals);
        assertThat(state(jobId)).containsEntry("job_status", "PENDING")
                .containsEntry("session_status", "EVALUATING").containsEntry("dispatch_attempts", 4);
    }

    @Test
    @DisplayName("두 파드가 같은 작업을 선점해도 AI로는 한 번만 보낸다")
    void concurrentDispatchersClaimOnlyOnce() {
        UUID jobId = queueEvaluation("PRACTICE");

        Mono.when(dispatcher.runDueJobs(), dispatcher.runDueJobs()).block(TIMEOUT);

        assertThat(requests).hasSize(1);
        assertThat(state(jobId)).containsEntry("job_status", "DISPATCHED").containsEntry("dispatch_attempts", 1);
    }

    @Test
    @DisplayName("재선점 뒤 이전 성공·재시도·거절은 최신 작업과 회차를 바꾸지 않는다")
    void ignoresOutcomesFromAnExpiredClaim() {
        UUID jobId = queueEvaluation("PRACTICE");
        Duration lease = Duration.ofSeconds(15);
        var previous = repository.claimDue(1, 4, lease).single().block(TIMEOUT);
        assertThat(previous).isNotNull();
        assertThat(previous.jobId()).isEqualTo(jobId);

        makeDue(jobId);
        var current = repository.claimDue(1, 4, lease).single().block(TIMEOUT);
        assertThat(current).isNotNull();
        assertThat(current.jobId()).isEqualTo(jobId);
        assertThat(current.attemptNo()).isEqualTo(previous.attemptNo());
        assertThat(current.dispatchAttempts()).isEqualTo(previous.dispatchAttempts() + 1);
        var before = state(jobId);
        assertThat(before).containsEntry("job_status", "PENDING")
                .containsEntry("session_status", "EVALUATING").containsEntry("next_dispatch_at", current.leaseUntil());

        assertThat(repository.accept(previous, Duration.ofMinutes(1)).block(TIMEOUT)).isZero();
        assertThat(repository.scheduleRetry(previous, Duration.ofSeconds(10)).block(TIMEOUT)).isZero();
        assertThat(repository.reject(previous, "AI_DISPATCH_REJECTED").block(TIMEOUT)).isZero();
        assertThat(state(jobId)).isEqualTo(before);

        assertThat(repository.accept(current, Duration.ofMinutes(1)).block(TIMEOUT)).isEqualTo(1L);
        assertThat(state(jobId)).containsEntry("job_status", "DISPATCHED");
    }

    private UUID queueEvaluation(String mode) {
        return database.sql("""
                WITH created AS (
                    INSERT INTO sessions(project_id, user_id, mode, status, started_at, ended_at)
                    SELECT id, user_id, CAST(:mode AS session_mode), 'EVALUATING', now(), now()
                    FROM projects WHERE id = 1 RETURNING id
                )
                INSERT INTO evaluation_jobs(session_id) SELECT id FROM created RETURNING job_id
                """).bind("mode", mode).mapValue(UUID.class).one().block(TIMEOUT);
    }

    private long sessionId(UUID jobId) {
        return database.sql("SELECT session_id FROM evaluation_jobs WHERE job_id = :jobId")
                .bind("jobId", jobId).mapValue(Long.class).one().block(TIMEOUT);
    }

    private Map<String, Object> state(UUID jobId) {
        return database.sql("""
                SELECT j.status::text AS job_status, s.status::text AS session_status, j.dispatch_attempts,
                       j.error_code, j.completed_at IS NOT NULL AS completed, j.next_dispatch_at
                FROM evaluation_jobs j JOIN sessions s ON s.id = j.session_id WHERE j.job_id = :jobId
                """).bind("jobId", jobId).fetch().one().block(TIMEOUT);
    }

    private boolean retryDelayIsScheduled(UUID jobId, int seconds) {
        return Boolean.TRUE.equals(database.sql("""
                SELECT next_dispatch_at - statement_timestamp()
                       BETWEEN (:seconds - 2) * interval '1 second' AND :seconds * interval '1 second'
                FROM evaluation_jobs WHERE job_id = :jobId
                """).bind("seconds", seconds).bind("jobId", jobId).mapValue(Boolean.class).one().block(TIMEOUT));
    }

    private void makeDue(UUID jobId) {
        database.sql("UPDATE evaluation_jobs SET next_dispatch_at = now() WHERE job_id = :jobId")
                .bind("jobId", jobId).fetch().rowsUpdated().block(TIMEOUT);
    }
}
