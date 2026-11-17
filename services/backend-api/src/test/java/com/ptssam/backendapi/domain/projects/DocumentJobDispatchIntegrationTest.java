package com.ptssam.backendapi.domain.projects;

import com.ptssam.backendapi.domain.projects.dto.DocumentJobResult;
import com.ptssam.backendapi.domain.projects.entity.DocumentJobStatus;
import com.ptssam.backendapi.domain.projects.service.DocumentJobDispatcher;
import com.ptssam.backendapi.domain.projects.service.DocumentJobService;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.TestPropertySource;
import reactor.core.publisher.Mono;
import reactor.netty.DisposableServer;
import reactor.netty.http.server.HttpServer;
import reactor.netty.http.server.HttpServerResponse;
import tools.jackson.databind.ObjectMapper;

import java.net.URI;
import java.time.Duration;
import java.time.OffsetDateTime;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.function.BiFunction;

import static org.assertj.core.api.Assertions.assertThat;

@SpringBootTest(properties = "app.document-jobs.dispatch.enabled=false")
@ActiveProfiles({"local", "test"})
@TestPropertySource("classpath:application-test.properties")
class DocumentJobDispatchIntegrationTest {
    private static final String TOKEN = "dispatch-integration-test-token";
    private static final Duration TIMEOUT = Duration.ofSeconds(10);
    private static final Duration GRACE = Duration.ofMinutes(2);
    private static final Duration RECONCILE_INTERVAL = Duration.ofMinutes(1);
    private static final String FILES = """
            [{"fileType":"RFP","storageKey":"rfp-1.pdf"},
             {"fileType":"RFP","storageKey":"rfp-2.pdf"},
             {"fileType":"PROPOSAL","storageKey":"proposal.pdf"},
             {"fileType":"EXPECTED_QA","storageKey":"qa.pdf"}]
            """;

    @Autowired DatabaseClient database;
    @Autowired DocumentJobService jobs;
    @Autowired ObjectMapper mapper;

    private final List<Request> requests = new CopyOnWriteArrayList<>();
    private DisposableServer ai;
    private long ownerId;
    private long projectId;
    private UUID jobId;

    @BeforeEach
    void registerJob() {
        ownerId = database.sql("INSERT INTO users (email, password, name) VALUES (:email, 'unused', 'Owner') RETURNING id")
                .bind("email", UUID.randomUUID() + "@example.invalid").mapValue(Long.class).one().block(TIMEOUT);
        projectId = database.sql("INSERT INTO projects (user_id, title, status) VALUES (:owner, 'Docs', 'PROCESSING') RETURNING id")
                .bind("owner", ownerId).mapValue(Long.class).one().block(TIMEOUT);
        jobId = database.sql("""
                INSERT INTO project_document_jobs (project_id, files)
                VALUES (:project, CAST(:files AS jsonb)) RETURNING job_id
                """)
                .bind("project", projectId).bind("files", FILES).mapValue(UUID.class).one().block(TIMEOUT);
    }

    @AfterEach
    void cleanUp() {
        if (ai != null) {
            ai.disposeNow(TIMEOUT);
        }
        database.sql("DELETE FROM project_document_jobs WHERE project_id = :id").bind("id", projectId)
                .then().then(database.sql("DELETE FROM projects WHERE id = :id").bind("id", projectId).then())
                .then(database.sql("DELETE FROM users WHERE id = :id").bind("id", ownerId).then())
                .block(TIMEOUT);
    }

    @Test
    void concurrentDispatchersSendTheJobOnceAndOnlyMarkItDispatched() {
        var first = startAi((response, attempt) -> response.status(202).send().then());

        Mono.when(first.dispatchDueJobs(), dispatcher().dispatchDueJobs()).block(TIMEOUT);

        assertThat(requests).hasSize(1);
        Request request = requests.getFirst();
        assertThat(request.path()).isEqualTo("/internal/document-jobs");
        assertThat(request.authorization()).isEqualTo("Bearer " + TOKEN);
        var body = mapper.readTree(request.body());
        assertThat(body.path("jobId").asText()).isEqualTo(jobId.toString());
        assertThat(body.path("projectId").asText()).isEqualTo(Long.toString(projectId));
        assertThat(body.path("files")).isEqualTo(mapper.readTree(FILES));
        assertThat(state()).isEqualTo(new State("DISPATCHED", "PROCESSING", 1, null));
        assertThat(nextReconcileAt()).isAfter(OffsetDateTime.now());
    }

    @Test
    void retriesWithTheSameRequestWhenAiReceivesItButDoesNotRespond() {
        var dispatcher = startAi((response, attempt) -> attempt == 1
                ? Mono.never() : response.status(202).send().then());

        dispatcher.dispatchDueJobs().block(TIMEOUT);
        assertThat(state()).isEqualTo(new State("PENDING", "PROCESSING", 1, null));
        dispatcher.dispatchDueJobs().block(TIMEOUT);
        assertThat(requests).hasSize(1);

        makeDue();
        dispatcher.dispatchDueJobs().block(TIMEOUT);
        assertThat(requests).hasSize(2);
        assertThat(requests.get(1)).isEqualTo(requests.getFirst());
        assertThat(state()).isEqualTo(new State("DISPATCHED", "PROCESSING", 2, null));
    }

    @Test
    void callbackCanCommitBeforeAiAcknowledgesTheRequest() {
        var dispatcher = startAi((response, attempt) -> jobs.applyResult(jobId,
                        new DocumentJobResult(DocumentJobStatus.SUCCEEDED, null))
                .then(Mono.defer(() -> response.status(202).send().then())));

        dispatcher.dispatchDueJobs().block(TIMEOUT);

        assertThat(requests).hasSize(1);
        assertThat(state()).isEqualTo(new State("SUCCEEDED", "READY", 1, null));
    }

    @Test
    void recoversExpiredClaimAndIgnoresLateAcknowledgmentFromTheOldAttempt() {
        var dispatcher = startAi((response, attempt) -> response.status(503).send().then());
        var oldClaim = jobs.claimDispatches(1, 4, Duration.ofSeconds(15), GRACE).block(TIMEOUT).getFirst();
        dispatcher.dispatchDueJobs().block(TIMEOUT);
        assertThat(requests).isEmpty();

        makeDue();
        dispatcher.dispatchDueJobs().block(TIMEOUT);
        jobs.markDispatched(oldClaim.claim(), RECONCILE_INTERVAL).block(TIMEOUT);

        assertThat(requests).hasSize(1);
        assertThat(state()).isEqualTo(new State("PENDING", "PROCESSING", 2, null));
    }

    @Test
    void recoversAfterAiAcceptedTheJobButNoPostResponseConfirmedIt() {
        var dispatcher = startAi((response, attempt) -> switch (attempt) {
            case 1 -> Mono.never();
            case 5 -> replyWithResult(response, jobId, "SUCCEEDED", null);
            default -> response.status(503).send().then();
        });
        for (int attempt = 1; attempt <= 4; attempt++) {
            makeDue();
            dispatcher.dispatchDueJobs().block(TIMEOUT);
            assertThat(state()).isEqualTo(new State("PENDING", "PROCESSING", attempt, null));
        }
        dispatcher.runDueJobs().block(TIMEOUT);
        assertThat(state().jobStatus()).isEqualTo("PENDING");
        assertThat(requests).hasSize(4);

        makeDue();
        dispatcher(false).runDueJobs().block(TIMEOUT);
        assertThat(state()).isEqualTo(new State("PENDING", "PROCESSING", 4, null));
        assertThat(requests).hasSize(4);

        dispatcher.runDueJobs().block(TIMEOUT);

        assertThat(requests.subList(0, 4)).containsOnly(requests.getFirst());
        assertThat(requests.get(4)).isEqualTo(new Request(
                "GET", "/internal/document-jobs/" + jobId, "Bearer " + TOKEN, ""));
        assertThat(state()).isEqualTo(new State("SUCCEEDED", "READY", 4, null));
    }

    @Test
    void twoPollersConfirmTheSamePendingJobWithOneGet() {
        setPendingAttempts(4);
        var dispatcher = startAi((response, attempt) -> replyWithResult(response, jobId, "RUNNING", null));

        Mono.when(dispatcher.reconcileDueJobs(), dispatcher().reconcileDueJobs()).block(TIMEOUT);

        assertThat(requests).containsExactly(new Request(
                "GET", "/internal/document-jobs/" + jobId, "Bearer " + TOKEN, ""));
        assertThat(state()).isEqualTo(new State("DISPATCHED", "PROCESSING", 4, null));
        assertThat(nextReconcileAt()).isAfter(OffsetDateTime.now());
    }

    @Test
    void notFoundKeepsTheJobPendingAndADelayedCallbackCanFinishIt() {
        setPendingAttempts(4);
        var dispatcher = startAi((response, attempt) -> response.status(404).send().then());

        dispatcher.reconcileDueJobs().block(TIMEOUT);
        dispatcher.reconcileDueJobs().block(TIMEOUT);
        assertThat(requests).hasSize(1);
        assertThat(state()).isEqualTo(new State("PENDING", "PROCESSING", 4, null));

        jobs.applyResult(jobId, new DocumentJobResult(DocumentJobStatus.SUCCEEDED, null)).block(TIMEOUT);

        assertThat(state()).isEqualTo(new State("SUCCEEDED", "READY", 4, null));
    }

    @Test
    void stalePostCannotOverwriteTheGetClaimForTheSameAttempt() {
        setPendingAttempts(3);
        var postClaim = jobs.claimDispatches(1, 4, Duration.ofSeconds(15), GRACE).block(TIMEOUT).getFirst().claim();
        makeDue();
        var getClaim = jobs.claimUnconfirmedDispatches(4, 1, RECONCILE_INTERVAL).block(TIMEOUT).getFirst();

        jobs.scheduleDispatchRetry(postClaim, Duration.ZERO).block(TIMEOUT);
        jobs.markDispatched(postClaim, RECONCILE_INTERVAL).block(TIMEOUT);

        assertThat(state()).isEqualTo(new State("PENDING", "PROCESSING", 4, null));
        assertThat(jobs.claimUnconfirmedDispatches(4, 1, RECONCILE_INTERVAL).block(TIMEOUT)).isEmpty();
        jobs.markDispatched(getClaim, RECONCILE_INTERVAL).block(TIMEOUT);
        assertThat(state()).isEqualTo(new State("DISPATCHED", "PROCESSING", 4, null));
    }

    @Test
    void rejectsAnInvalidServiceTokenWithoutRetryingTheFirstAttempt() {
        var dispatcher = startAi((response, attempt) -> response.status(401).send().then());

        dispatcher.dispatchDueJobs().block(TIMEOUT);
        dispatcher.dispatchDueJobs().block(TIMEOUT);

        assertThat(requests).hasSize(1);
        assertThat(state()).isEqualTo(new State("FAILED", "FAILED", 1, "AI_DISPATCH_REJECTED"));
    }

    @Test
    void twoPollersRecoverALegacyJobWithOneGetWhenTheCallbackIsLost() {
        markAsDispatched();
        var first = startAi((response, attempt) -> replyWithResult(response, jobId, "SUCCEEDED", null));

        Mono.when(first.reconcileDueJobs(), dispatcher().reconcileDueJobs()).block(TIMEOUT);

        assertThat(requests).containsExactly(new Request(
                "GET", "/internal/document-jobs/" + jobId, "Bearer " + TOKEN, ""));
        assertThat(state()).isEqualTo(new State("SUCCEEDED", "READY", 1, null));
        assertThat(nextReconcileAt()).isNull();
    }

    @Test
    void ignoresMismatchedAndInvalidResultsThenAppliesTheAuthoritativeFailure() {
        markAsDispatched();
        // 잘못된 응답용 ID는 테스트 스레드에서 생성한다. 이벤트 루프에서 난수 파일을 읽지 않는다.
        UUID mismatchedJobId = UUID.randomUUID();
        var dispatcher = startAi((response, attempt) -> switch (attempt) {
            case 1 -> replyWithResult(response, mismatchedJobId, "SUCCEEDED", null);
            case 2 -> replyWithResult(response, jobId, "FAILED", "invalid code");
            default -> replyWithResult(response, jobId, "FAILED", "DOCUMENT_PARSE_FAILED");
        });

        for (int attempt = 0; attempt < 2; attempt++) {
            dispatcher.reconcileDueJobs().block(TIMEOUT);
            assertThat(state()).isEqualTo(new State("DISPATCHED", "PROCESSING", 1, null));
            assertThat(nextReconcileAt()).isAfter(OffsetDateTime.now());
            makeReconciliationDue();
        }
        dispatcher.reconcileDueJobs().block(TIMEOUT);

        assertThat(requests).hasSize(3);
        assertThat(state()).isEqualTo(new State("FAILED", "FAILED", 1, "DOCUMENT_PARSE_FAILED"));
        assertThat(nextReconcileAt()).isNull();
    }

    @ParameterizedTest
    @ValueSource(strings = {"SUCCEEDED", "FAILED"})
    void preservesTheCallbackResultWhenItArrivesBeforeTheGetResponse(String aiStatus) {
        markAsDispatched();
        var dispatcher = startAi((response, attempt) -> jobs.applyResult(jobId,
                        new DocumentJobResult(DocumentJobStatus.SUCCEEDED, null))
                .then(Mono.defer(() -> replyWithResult(
                        response, jobId, aiStatus, "FAILED".equals(aiStatus) ? "DOCUMENT_PARSE_FAILED" : null))));

        dispatcher.reconcileDueJobs().block(TIMEOUT);
        dispatcher.reconcileDueJobs().block(TIMEOUT);

        assertThat(requests).hasSize(1);
        assertThat(state()).isEqualTo(new State("SUCCEEDED", "READY", 1, null));
        assertThat(nextReconcileAt()).isNull();
    }

    @Test
    void waitsAfterRunningAndHttpErrorsWithoutFailingTheProject() {
        markAsDispatched();
        var dispatcher = startAi((response, attempt) -> switch (attempt) {
            case 1 -> replyWithResult(response, jobId, "RUNNING", null);
            case 2 -> response.status(404).send().then();
            default -> response.status(503).send().then();
        });

        for (int attempt = 1; attempt <= 3; attempt++) {
            dispatcher.reconcileDueJobs().block(TIMEOUT);
            dispatcher.reconcileDueJobs().block(TIMEOUT);
            assertThat(requests).hasSize(attempt);
            assertThat(state()).isEqualTo(new State("DISPATCHED", "PROCESSING", 1, null));
            assertThat(nextReconcileAt()).isAfter(OffsetDateTime.now());
            makeReconciliationDue();
        }
    }

    @Test
    void retriesAfterAClaimedPollerDisappears() {
        markAsDispatched();
        var dispatcher = startAi((response, attempt) -> replyWithResult(response, jobId, "SUCCEEDED", null));

        assertThat(jobs.claimReconciliations(1, RECONCILE_INTERVAL).block(TIMEOUT)).containsExactly(jobId);
        dispatcher.reconcileDueJobs().block(TIMEOUT);
        assertThat(requests).isEmpty();

        makeReconciliationDue();
        dispatcher.reconcileDueJobs().block(TIMEOUT);
        assertThat(state()).isEqualTo(new State("SUCCEEDED", "READY", 1, null));
    }

    @Test
    void recoveryPollsOnlyDispatchedJobsAndHonorsTheFlag() {
        var dispatcher = startAi((response, attempt) -> replyWithResult(response, jobId, "SUCCEEDED", null));
        dispatcher.reconcileDueJobs().block(TIMEOUT);

        markAsDispatched();
        dispatcher(false).reconcileDueJobs().block(TIMEOUT);

        assertThat(requests).isEmpty();
        assertThat(state()).isEqualTo(new State("DISPATCHED", "PROCESSING", 1, null));
    }

    private Mono<Void> replyWithResult(HttpServerResponse response, UUID id, String status, String errorCode) {
        var body = mapper.createObjectNode().put("jobId", id.toString()).put("status", status).put("errorCode", errorCode);
        return response.header(HttpHeaders.CONTENT_TYPE, MediaType.APPLICATION_JSON_VALUE)
                .sendString(Mono.just(body.toString())).then();
    }

    private DocumentJobDispatcher startAi(BiFunction<HttpServerResponse, Integer, Mono<Void>> respond) {
        ai = HttpServer.create().host("127.0.0.1").port(0)
                .handle((request, response) -> request.receive().aggregate().asString().defaultIfEmpty("").flatMap(body -> {
                    requests.add(new Request(request.method().name(), request.uri(),
                            request.requestHeaders().get(HttpHeaders.AUTHORIZATION), body));
                    return respond.apply(response, requests.size());
                }))
                .bindNow(TIMEOUT);
        return dispatcher();
    }

    private DocumentJobDispatcher dispatcher() {
        return dispatcher(true);
    }

    private DocumentJobDispatcher dispatcher(boolean reconcileEnabled) {
        var wsUrl = URI.create("ws://127.0.0.1:" + ai.port() + "/internal/ws/sessions?test=ws");
        var config = new DocumentJobDispatcher.DispatchProperties(TOKEN, GRACE, reconcileEnabled, RECONCILE_INTERVAL);
        return new DocumentJobDispatcher(jobs, mapper, wsUrl, config);
    }

    private void markAsDispatched() {
        database.sql("UPDATE project_document_jobs SET status = 'DISPATCHED', dispatch_attempts = 1 WHERE job_id = :id")
                .bind("id", jobId).then().block(TIMEOUT);
    }

    private void makeReconciliationDue() {
        database.sql("UPDATE project_document_jobs SET next_reconcile_at = CURRENT_TIMESTAMP WHERE job_id = :id")
                .bind("id", jobId).then().block(TIMEOUT);
    }

    private OffsetDateTime nextReconcileAt() {
        return database.sql("SELECT next_reconcile_at FROM project_document_jobs WHERE job_id = :id AND next_reconcile_at IS NOT NULL")
                .bind("id", jobId).mapValue(OffsetDateTime.class).one().block(TIMEOUT);
    }

    private void makeDue() {
        database.sql("UPDATE project_document_jobs SET next_dispatch_at = CURRENT_TIMESTAMP WHERE job_id = :id")
                .bind("id", jobId).then().block(TIMEOUT);
    }

    private void setPendingAttempts(int attempts) {
        database.sql("UPDATE project_document_jobs SET dispatch_attempts = :attempts WHERE job_id = :id")
                .bind("id", jobId).bind("attempts", attempts).then().block(TIMEOUT);
    }

    private State state() {
        return database.sql("""
                SELECT j.status AS job_status, p.status::text AS project_status, j.dispatch_attempts, j.error_code
                FROM project_document_jobs j JOIN projects p ON p.id = j.project_id
                WHERE j.job_id = :id
                """)
                .bind("id", jobId).map((row, metadata) -> new State(row.get("job_status", String.class),
                        row.get("project_status", String.class), row.get("dispatch_attempts", Integer.class),
                        row.get("error_code", String.class)))
                .one().block(TIMEOUT);
    }

    private record Request(String method, String path, String authorization, String body) {}

    private record State(String jobStatus, String projectStatus, int attempts, String errorCode) {}
}
