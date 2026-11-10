package com.ptssam.backendapi.domain.projects;

import com.ptssam.backendapi.domain.projects.dto.DocumentJobResult;
import com.ptssam.backendapi.domain.projects.entity.DocumentJobStatus;
import com.ptssam.backendapi.domain.projects.repository.DocumentJobRepository;
import com.ptssam.backendapi.domain.projects.service.DocumentJobDispatcher;
import com.ptssam.backendapi.domain.projects.service.DocumentJobService;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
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
    private static final String FILES = """
            [{"fileType":"RFP","storageKey":"rfp-1.pdf"},
             {"fileType":"RFP","storageKey":"rfp-2.pdf"},
             {"fileType":"PROPOSAL","storageKey":"proposal.pdf"},
             {"fileType":"EXPECTED_QA","storageKey":"qa.pdf"}]
            """;

    @Autowired DatabaseClient database;
    @Autowired DocumentJobService jobs;
    @Autowired DocumentJobRepository repository;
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
        repository.markDispatched(oldClaim).block(TIMEOUT);

        assertThat(requests).hasSize(1);
        assertThat(state()).isEqualTo(new State("PENDING", "PROCESSING", 2, null));
    }

    @Test
    void exhaustsFourAttemptsThenFailsProjectAndJobAfterGrace() {
        var dispatcher = startAi((response, attempt) -> response.status(503).send().then());
        for (int attempt = 1; attempt <= 4; attempt++) {
            makeDue();
            dispatcher.dispatchDueJobs().block(TIMEOUT);
            assertThat(state()).isEqualTo(new State("PENDING", "PROCESSING", attempt, null));
        }
        dispatcher.dispatchDueJobs().block(TIMEOUT);
        assertThat(state().jobStatus()).isEqualTo("PENDING");
        assertThat(requests).hasSize(4);

        makeDue();
        dispatcher.dispatchDueJobs().block(TIMEOUT);

        assertThat(requests).hasSize(4);
        assertThat(state()).isEqualTo(new State("FAILED", "FAILED", 4, "AI_DISPATCH_UNCONFIRMED"));
    }

    @Test
    void rejectsAnInvalidServiceTokenWithoutRetryingTheFirstAttempt() {
        var dispatcher = startAi((response, attempt) -> response.status(401).send().then());

        dispatcher.dispatchDueJobs().block(TIMEOUT);
        dispatcher.dispatchDueJobs().block(TIMEOUT);

        assertThat(requests).hasSize(1);
        assertThat(state()).isEqualTo(new State("FAILED", "FAILED", 1, "AI_DISPATCH_REJECTED"));
    }

    private DocumentJobDispatcher startAi(BiFunction<HttpServerResponse, Integer, Mono<Void>> respond) {
        ai = HttpServer.create().host("127.0.0.1").port(0)
                .handle((request, response) -> request.receive().aggregate().asString().flatMap(body -> {
                    requests.add(new Request(request.uri(), request.requestHeaders().get("Authorization"), body));
                    return respond.apply(response, requests.size());
                }))
                .bindNow(TIMEOUT);
        return dispatcher();
    }

    private DocumentJobDispatcher dispatcher() {
        var wsUrl = URI.create("ws://127.0.0.1:" + ai.port() + "/internal/ws/sessions?test=ws");
        var config = new DocumentJobDispatcher.DispatchProperties(TOKEN, GRACE);
        return new DocumentJobDispatcher(jobs, repository, mapper, wsUrl, config);
    }

    private void makeDue() {
        database.sql("UPDATE project_document_jobs SET next_dispatch_at = CURRENT_TIMESTAMP WHERE job_id = :id")
                .bind("id", jobId).then().block(TIMEOUT);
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

    private record Request(String path, String authorization, String body) {}

    private record State(String jobStatus, String projectStatus, int attempts, String errorCode) {}
}
