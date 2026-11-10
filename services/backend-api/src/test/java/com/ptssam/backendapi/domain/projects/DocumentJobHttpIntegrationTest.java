package com.ptssam.backendapi.domain.projects;

import com.ptssam.backendapi.global.security.JwtService;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.http.MediaType;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.TestPropertySource;
import org.springframework.test.web.reactive.server.WebTestClient;

import java.time.Duration;
import java.util.Map;
import java.util.UUID;

@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT,
        properties = "app.document-jobs.callback-token=" + DocumentJobHttpIntegrationTest.WORKER_TOKEN)
@ActiveProfiles({"local", "test"})
@TestPropertySource("classpath:application-test.properties")
class DocumentJobHttpIntegrationTest {

    static final String WORKER_TOKEN = "document-worker-test-only-token";
    private static final String CALLBACK = "/api/internal/document-jobs/{jobId}/result";
    private static final String DETAIL = "/api/project/{projectId}";
    private static final Map<String, String> SUCCESS = Map.of("status", "SUCCEEDED");
    private static final Map<String, String> FAILURE = Map.of("status", "FAILED", "errorCode", "DOCUMENT_PARSE_FAILED");
    private static final Duration TIMEOUT = Duration.ofSeconds(10);

    @Autowired DatabaseClient database;
    @Autowired JwtService jwt;
    @LocalServerPort int port;

    private WebTestClient client;
    private long owner;

    @BeforeEach
    void setUp() {
        client = WebTestClient.bindToServer().baseUrl("http://localhost:" + port).responseTimeout(TIMEOUT).build();
        owner = createUser();
    }

    @Test
    void ownerCanSeeAnUploadingProjectBeforeJobRegistration() {
        long project = createProject("UPLOADING");
        detail(project, owner).expectStatus().isOk().expectBody()
                .jsonPath("$.data.projectId").isEqualTo(Long.toString(project))
                .jsonPath("$.data.title").isEqualTo("Documents")
                .jsonPath("$.data.status").isEqualTo("UPLOADING")
                .jsonPath("$.data.createdAt").isNotEmpty()
                .jsonPath("$.data.presentationAt").isEqualTo(null)
                .jsonPath("$.data.jobStatus").isEqualTo(null)
                .jsonPath("$.data.errorCode").isEqualTo(null);
        detail(project, createUser()).expectStatus().isNotFound();
    }

    @Test
    void acceptsEarlyResultForClaimedJobAndRejectsConflictingReplay() {
        long project = createProject("PROCESSING");
        UUID job = createJob(project, "PENDING", 1);
        detail(project, owner).expectStatus().isOk().expectBody().jsonPath("$.data.jobStatus").isEqualTo("PENDING");

        callback(job, WORKER_TOKEN, SUCCESS).expectStatus().isNoContent();
        callback(job, WORKER_TOKEN, SUCCESS).expectStatus().isNoContent();
        callback(job, WORKER_TOKEN, FAILURE).expectStatus().isEqualTo(409);
        detail(project, owner).expectStatus().isOk().expectBody()
                .jsonPath("$.data.status").isEqualTo("READY")
                .jsonPath("$.data.jobStatus").isEqualTo("SUCCEEDED")
                .jsonPath("$.data.errorCode").isEqualTo(null);
    }

    @Test
    void showsFinalFailureAndRequiresAnErrorCode() {
        long project = createProject("PROCESSING");
        UUID job = createJob(project, "DISPATCHED", 1);
        callback(job, WORKER_TOKEN, Map.of("status", "FAILED")).expectStatus().isBadRequest();
        callback(job, WORKER_TOKEN, FAILURE).expectStatus().isNoContent();
        detail(project, owner).expectStatus().isOk().expectBody()
                .jsonPath("$.data.status").isEqualTo("FAILED")
                .jsonPath("$.data.jobStatus").isEqualTo("FAILED")
                .jsonPath("$.data.errorCode").isEqualTo("DOCUMENT_PARSE_FAILED");
    }

    @Test
    void confinesWorkerTokenToCallbackAndRejectsUnclaimedOrMissingJobs() {
        long project = createProject("PROCESSING");
        UUID job = createJob(project, "PENDING", 0);
        callback(job, null, SUCCESS).expectStatus().isUnauthorized();
        callback(job, jwt.createAccessToken(owner), SUCCESS).expectStatus().isUnauthorized();
        callback(job, WORKER_TOKEN, SUCCESS).expectStatus().isEqualTo(409);
        callback(UUID.randomUUID(), WORKER_TOKEN, SUCCESS).expectStatus().isNotFound();
        client.get().uri(DETAIL, project).headers(headers -> headers.setBearerAuth(WORKER_TOKEN))
                .exchange().expectStatus().isUnauthorized();
    }

    @Test
    void rollsBackJobUpdateWhenProjectCannotTransition() {
        long project = createProject("UPLOADING");
        UUID job = createJob(project, "DISPATCHED", 1);
        callback(job, WORKER_TOKEN, SUCCESS).expectStatus().isEqualTo(409);
        detail(project, owner).expectStatus().isOk().expectBody()
                .jsonPath("$.data.status").isEqualTo("UPLOADING")
                .jsonPath("$.data.jobStatus").isEqualTo("DISPATCHED");
    }

    private WebTestClient.ResponseSpec callback(UUID jobId, String token, Map<String, String> body) {
        return client.post().uri(CALLBACK, jobId).headers(headers -> {
            if (token != null) headers.setBearerAuth(token);
        }).contentType(MediaType.APPLICATION_JSON).bodyValue(body).exchange();
    }

    private WebTestClient.ResponseSpec detail(long projectId, long userId) {
        return client.get().uri(DETAIL, projectId).headers(headers -> headers.setBearerAuth(jwt.createAccessToken(userId)))
                .exchange();
    }

    private long createUser() {
        return database.sql("INSERT INTO users (email, password, name) VALUES (:email, 'unused', 'Owner') RETURNING id")
                .bind("email", UUID.randomUUID() + "@example.invalid").mapValue(Long.class).one().block(TIMEOUT);
    }

    private long createProject(String status) {
        return database.sql("""
                INSERT INTO projects (user_id, title, status) VALUES (:owner, 'Documents', CAST(:status AS project_status))
                RETURNING id
                """).bind("owner", owner).bind("status", status).mapValue(Long.class).one().block(TIMEOUT);
    }

    private UUID createJob(long project, String status, int attempts) {
        return database.sql("""
                INSERT INTO project_document_jobs (project_id, files, status, dispatch_attempts)
                VALUES (:project, '[]'::jsonb, :status, :attempts) RETURNING job_id
                """).bind("project", project).bind("status", status).bind("attempts", attempts)
                .mapValue(UUID.class).one().block(TIMEOUT);
    }
}
