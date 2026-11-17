package com.ptssam.backendapi.domain.projects;

import com.ptssam.backendapi.global.security.JwtService;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Named;
import org.junit.jupiter.api.Nested;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.MethodSource;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.http.MediaType;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.TestPropertySource;
import org.springframework.test.web.reactive.server.WebTestClient;
import org.springframework.transaction.ReactiveTransactionManager;
import org.springframework.transaction.reactive.TransactionalOperator;
import reactor.core.publisher.Sinks;

import java.time.Duration;
import java.util.Map;
import java.util.UUID;
import java.util.stream.Stream;

@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT,
        properties = "app.document-jobs.callback-token=" + DocumentJobHttpIntegrationTest.WORKER_TOKEN)
@ActiveProfiles({"local", "test"})
@TestPropertySource("classpath:application-test.properties")
@DisplayName("[API] 프로젝트 · 상세 조회·문서 분석 결과 수신")
class DocumentJobHttpIntegrationTest {

    static final String WORKER_TOKEN = "document-worker-test-only-token";
    private static final String CALLBACK = "/api/internal/document-jobs/{jobId}/result";
    private static final String DETAIL = "/api/project/{projectId}";
    private static final Map<String, String> SUCCESS = Map.of("status", "SUCCEEDED");
    private static final Map<String, String> FAILURE = Map.of("status", "FAILED", "errorCode", "DOCUMENT_PARSE_FAILED");
    private static final Duration TIMEOUT = Duration.ofSeconds(10);

    @Autowired DatabaseClient database;
    @Autowired JwtService jwt;
    @Autowired ReactiveTransactionManager transactions;
    @LocalServerPort int port;

    private WebTestClient client;
    private long owner;

    @BeforeEach
    void setUp() {
        client = WebTestClient.bindToServer().baseUrl("http://localhost:" + port).responseTimeout(TIMEOUT).build();
        owner = createUser();
    }

    @Nested
    @DisplayName("GET /api/project/{projectId} · 프로젝트 상세")
    class ProjectDetail {

        @DisplayName("분석 작업 등록 전 → 소유자만 업로드 중 프로젝트 조회")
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
    }

    @Nested
    @DisplayName("POST /api/internal/document-jobs/{jobId}/result · 결과 수신")
    class WorkerResult {

        @DisplayName("선점된 작업의 이른 통지 → 반영·동일 재통지 허용·충돌 거절")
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

        @DisplayName("실패 결과 통지 → 오류 코드 검증·최종 실패 조회")
        @Test
        void showsFinalFailureAndRequiresAnErrorCode() {
            long project = createProject("PROCESSING");
            UUID job = createJob(project, "DISPATCHED", 1);
            callback(job, WORKER_TOKEN, Map.of("status", "FAILED")).expectStatus().isBadRequest();
            callback(job, WORKER_TOKEN, Map.of("status", "FAILED", "errorCode", "invalid code"))
                    .expectStatus().isBadRequest();
            callback(job, WORKER_TOKEN, FAILURE).expectStatus().isNoContent();
            detail(project, owner).expectStatus().isOk().expectBody()
                    .jsonPath("$.data.status").isEqualTo("FAILED")
                    .jsonPath("$.data.jobStatus").isEqualTo("FAILED")
                    .jsonPath("$.data.errorCode").isEqualTo("DOCUMENT_PARSE_FAILED");
        }

        @DisplayName("잘못된 인증·미선점·없는 작업 거절 및 워커 토큰의 상세 조회 차단")
        @Test
        void confinesWorkerTokenToCallbackAndRejectsUnclaimedOrMissingJobs() {
            long project = createProject("PROCESSING");
            UUID job = createJob(project, "PENDING", 0);
            callback(job, null, SUCCESS).expectStatus().isUnauthorized();
            callback(job, jwt.createAccessToken(owner, 0), SUCCESS).expectStatus().isUnauthorized();
            callback(job, WORKER_TOKEN, SUCCESS).expectStatus().isEqualTo(409);
            callback(UUID.randomUUID(), WORKER_TOKEN, SUCCESS).expectStatus().isNotFound();
            client.get().uri(DETAIL, project).headers(headers -> headers.setBearerAuth(WORKER_TOKEN))
                    .exchange().expectStatus().isUnauthorized();
        }

        @DisplayName("프로젝트 상태 변경 불가 → 작업 결과 반영 롤백")
        @Test
        void rollsBackJobUpdateWhenProjectCannotTransition() {
            long project = createProject("UPLOADING");
            UUID job = createJob(project, "DISPATCHED", 1);
            callback(job, WORKER_TOKEN, SUCCESS).expectStatus().isEqualTo(409);
            detail(project, owner).expectStatus().isOk().expectBody()
                    .jsonPath("$.data.status").isEqualTo("UPLOADING")
                    .jsonPath("$.data.jobStatus").isEqualTo("DISPATCHED");
        }

        @DisplayName("DB 잠금 대기 초과 → 503·잠금 해제 후 재통지 성공")
        @ParameterizedTest(name = "{index}. {0}")
        @MethodSource("com.ptssam.backendapi.domain.projects.DocumentJobHttpIntegrationTest#lockedRowCases")
        void returns503WhilePostgresHoldsALockAndAcceptsTheCallbackAfterRelease(boolean lockProject) {
            long project = createProject("PROCESSING");
            UUID job = createJob(project, "PENDING", 4);
            var locked = Sinks.<Void>one();
            var release = Sinks.<Void>one();
            String sql = lockProject
                    ? "SELECT id FROM projects WHERE id = :id FOR UPDATE"
                    : "SELECT job_id FROM project_document_jobs WHERE job_id = :id FOR UPDATE";
            var holdLock = TransactionalOperator.create(transactions).transactional(
                    database.sql(sql).bind("id", lockProject ? project : job)
                            .map((row, metadata) -> row.get(0)).one()
                            .doOnNext(ignored -> locked.tryEmitEmpty())
                            .then(release.asMono())).toFuture();

            try {
                locked.asMono().block(TIMEOUT);
                callback(job, WORKER_TOKEN, SUCCESS).expectStatus().isEqualTo(503);
                detail(project, owner).expectStatus().isOk().expectBody()
                        .jsonPath("$.data.status").isEqualTo("PROCESSING")
                        .jsonPath("$.data.jobStatus").isEqualTo("PENDING")
                        .jsonPath("$.data.errorCode").isEqualTo(null);
            } finally {
                release.tryEmitEmpty();
                holdLock.orTimeout(TIMEOUT.toSeconds(), java.util.concurrent.TimeUnit.SECONDS).join();
            }

            callback(job, WORKER_TOKEN, SUCCESS).expectStatus().isNoContent();
            detail(project, owner).expectStatus().isOk().expectBody()
                    .jsonPath("$.data.status").isEqualTo("READY")
                    .jsonPath("$.data.jobStatus").isEqualTo("SUCCEEDED");
        }
    }

    private WebTestClient.ResponseSpec callback(UUID jobId, String token, Map<String, String> body) {
        return client.post().uri(CALLBACK, jobId).headers(headers -> {
            if (token != null) headers.setBearerAuth(token);
        }).contentType(MediaType.APPLICATION_JSON).bodyValue(body).exchange();
    }

    private WebTestClient.ResponseSpec detail(long projectId, long userId) {
        return client.get().uri(DETAIL, projectId).headers(headers -> headers.setBearerAuth(jwt.createAccessToken(userId, 0)))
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

    static Stream<Named<Boolean>> lockedRowCases() {
        return Stream.of(
                Named.of("프로젝트 행 잠금", true),
                Named.of("분석 작업 행 잠금", false));
    }
}
