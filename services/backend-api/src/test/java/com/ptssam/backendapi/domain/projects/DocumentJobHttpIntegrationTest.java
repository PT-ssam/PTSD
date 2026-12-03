package com.ptssam.backendapi.domain.projects;

import com.ptssam.backendapi.support.TestHttp;
import com.ptssam.backendapi.global.security.JwtService;
import com.ptssam.backendapi.domain.projects.dto.DocumentJobClaim;
import com.ptssam.backendapi.domain.projects.repository.FileParsingJobRepository;
import com.ptssam.backendapi.domain.projects.service.DocumentJobService;
import com.ptssam.backendapi.domain.projects.service.ProjectService;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Named;
import org.junit.jupiter.api.Nested;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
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
import java.util.List;
import java.util.Map;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CyclicBarrier;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.function.IntConsumer;
import java.util.UUID;
import java.util.stream.Stream;

import static org.assertj.core.api.Assertions.assertThat;

@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT,
        properties = {"app.document-jobs.callback-token=" + DocumentJobHttpIntegrationTest.WORKER_TOKEN,
                "app.document-jobs.lock-timeout-ms=3000"})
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

    @Autowired FileParsingJobRepository fileJobs;
    @Autowired DocumentJobService documentJobs;
    @Autowired ProjectService projects;
    @Autowired DatabaseClient database;
    @Autowired JwtService jwt;
    @Autowired ReactiveTransactionManager transactions;
    @LocalServerPort int port;

    private WebTestClient client;
    private long owner;

    @BeforeEach
    void setUp() {
        client = TestHttp.client(port, TIMEOUT);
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
                    .jsonPath("$.data.failureDetail").isEmpty()
                    .jsonPath("$.data.failureStage").isEqualTo(null)
                    .jsonPath("$.data.jobStatus").isEqualTo(null)
                    .jsonPath("$.data.errorCode").isEqualTo(null);
            detail(project, createUser()).expectStatus().isNotFound();
        }
    }

    @Nested
    @DisplayName("제출 파일의 최종 처리 실패")
    @TestPropertySource(properties = {
            "app.file-embedding.index.enabled=false", "app.document-jobs.dispatch.enabled=false"
    })
    class SubmittedFileFailure {
        private static final String PARSE_RESULT = "/api/internal/file-parsing-jobs/{jobId}/result";
        private static final String EMBED_RESULT = "/api/internal/file-embedding-jobs/{jobId}/result";

        @ParameterizedTest(name = "{0}")
        @CsvSource({
                "제출 전 파싱 실패, true, false",
                "제출 후 파싱 실패, false, false",
                "제출 전 임베딩 실패, true, true",
                "제출 후 임베딩 실패, false, true"
        })
        @DisplayName("제출과 실패 통지 순서에 관계없이 프로젝트 목록과 상세에 최종 실패가 표시된다")
        void reflectsFinalFailure(String description, boolean failureBeforeSubmission, boolean embeddingFailure) {
            long project = createProject("UPLOADING");
            completeEmbedding(createParsingJob(project, "RFP", "rfp.pdf"));
            UUID proposalParse = createParsingJob(project, "PROPOSAL", "proposal.pdf");

            UUID failedJob = proposalParse;
            if (embeddingFailure) {
                postResult(PARSE_RESULT, proposalParse, WORKER_TOKEN, SUCCESS).expectStatus().isNoContent();
                failedJob = acceptEmbedding(proposalParse);
            }
            if (!failureBeforeSubmission) {
                projects.completeUploads(owner, project).block(TIMEOUT);
                assertThat(scanDraftsFor(project)).isEmpty();
                detail(project, owner).expectStatus().isOk().expectBody()
                        .jsonPath("$.data.status").isEqualTo("PROCESSING");
            }

            postResult(embeddingFailure ? EMBED_RESULT : PARSE_RESULT, failedJob, WORKER_TOKEN,
                    embeddingFailure ? Map.of("status", "FAILED", "errorCode", "EMBEDDING_FAILED") : FAILURE)
                    .expectStatus().isNoContent();
            if (failureBeforeSubmission) {
                assertThat(scanDraftsFor(project)).isEmpty();
                detail(project, owner).expectStatus().isOk().expectBody()
                        .jsonPath("$.data.status").isEqualTo("UPLOADING");
                projects.completeUploads(owner, project).block(TIMEOUT);
            }

            assertThat(scanDraftsFor(project)).isEmpty();
            assertThat(draftState(project)).containsEntry("dispatch_attempts", 0);
            assertThat(database.sql("SELECT type FROM user_notifications WHERE project_id=:p AND user_id=:u")
                    .bind("p", project).bind("u", owner).mapValue(String.class).all().collectList().block(TIMEOUT))
                    .containsExactly("PROJECT_ANALYSIS_FAILED");
            detail(project, owner).expectStatus().isOk().expectBody()
                    .jsonPath("$.data.status").isEqualTo("FAILED")
                    .jsonPath("$.data.jobStatus").isEqualTo("FAILED")
                    .jsonPath("$.data.failureDetail.fileIndexingEnabled").isEqualTo(false)
                    .jsonPath("$.data.failureDetail.successfulFileCount").isEqualTo(1)
                    .jsonPath("$.data.failureDetail.failedFiles.length()").isEqualTo(1)
                    .jsonPath("$.data.failureDetail.failedFiles[0].originalName").isEqualTo("proposal.pdf")
                    .jsonPath("$.data.failureDetail.failedFiles[0].errorCode").isEqualTo(
                            embeddingFailure ? "EMBEDDING_FAILED" : "DOCUMENT_PARSE_FAILED")
                    .jsonPath("$.data.failureStage").isEqualTo(embeddingFailure ? "FILE_EMBEDDING" : "FILE_PARSING")
                    .jsonPath("$.data.errorCode").isEqualTo(
                            embeddingFailure ? "DOCUMENT_EMBEDDING_FAILED" : "DOCUMENT_PARSE_FAILED");
            client.get().uri("/api/projects")
                    .headers(h -> h.setBearerAuth(jwt.createAccessToken(owner, 0)))
                    .exchange().expectStatus().isOk().expectBody()
                    .jsonPath("$.data[0].status").isEqualTo("FAILED")
                    .jsonPath("$.data[0].uploadedFileCount").isEqualTo(2)
                    .jsonPath("$.data[0].parsedFileCount").isEqualTo(embeddingFailure ? 2 : 1)
                    .jsonPath("$.data[0].embeddedFileCount").isEqualTo(1);
        }

        @Test
        void passesTheExactWorkerTableFailureThroughToItsSubmittedFile() {
            long project = createProject("UPLOADING");
            completeEmbedding(createParsingJob(project, "PROPOSAL", "proposal.pdf"));
            UUID failed = createParsingJob(project, "RFP", "tables.pdf");
            projects.completeUploads(owner, project).block(TIMEOUT);
            postResult(PARSE_RESULT, failed, WORKER_TOKEN, Map.of("status", "FAILED", "errorCode", "PDF_TABLE_DETECTION_CRASH"))
                    .expectStatus().isNoContent();
            assertThat(scanDraftsFor(project)).isEmpty();
            detail(project, owner).expectStatus().isOk().expectBody()
                    .jsonPath("$.data.failureDetail.failedFiles.length()").isEqualTo(1)
                    .jsonPath("$.data.failureDetail.failedFiles[0].originalName").isEqualTo("tables.pdf")
                    .jsonPath("$.data.failureDetail.failedFiles[0].stage").isEqualTo("FILE_PARSING")
                    .jsonPath("$.data.failureDetail.failedFiles[0].errorCode").isEqualTo("PDF_TABLE_DETECTION_CRASH")
                    .jsonPath("$.data.failureDetail.successfulFileCount").isEqualTo(1);
        }

        @Test
        @DisplayName("적재 기능이 꺼져 있으면 이전 적재 실패가 있어도 초안을 선점한다")
        void ignoresOldIndexFailureWhenIndexingIsDisabled() {
            long project = createProject("UPLOADING");
            completeEmbedding(createParsingJob(project, "RFP", "rfp.pdf"));
            var proposal = completeEmbedding(createParsingJob(project, "PROPOSAL", "proposal.pdf"));
            var updated = database.sql("""
                    UPDATE project_file_embedding_jobs SET index_status = 'FAILED',
                        artifact_key = 'previous/embedding.json', index_attempts = 1,
                        index_error_code = 'INVALID_EMBEDDING_ARTIFACT', next_index_at = NULL
                    WHERE job_id = :job
                    """).bind("job", proposal).fetch().rowsUpdated().block(TIMEOUT);
            assertThat(updated).isEqualTo(1L);
            projects.completeUploads(owner, project).block(TIMEOUT);

            try {
                UUID draftId = (UUID) draftState(project).get("job_id");
                assertThat(scanDraftsFor(project)).containsExactly(draftId);
                assertThat(draftState(project)).containsEntry("status", "PENDING")
                        .containsEntry("error_code", null).containsEntry("dispatch_attempts", 1);
                detail(project, owner).expectStatus().isOk().expectBody()
                        .jsonPath("$.data.status").isEqualTo("PROCESSING");
            } finally {
                database.sql("DELETE FROM project_document_jobs WHERE project_id = :id")
                        .bind("id", project).then().block(TIMEOUT);
            }
        }

        @Test
        @DisplayName("잠긴 실패 프로젝트를 건너뛰고 다른 프로젝트를 처리한 뒤 다음 검사에서 반영한다")
        void skipsLockedProjectUntilTheNextScan() {
            long lockedProject = submitWithParsingFailure("잠긴 실패 프로젝트");
            long otherProject = submitWithParsingFailure("별도 실패 프로젝트");
            var locked = Sinks.<Long>one();
            var release = Sinks.<Void>one();
            var hold = TransactionalOperator.create(transactions).transactional(database.sql("""
                            SELECT id FROM projects WHERE id = :id FOR NO KEY UPDATE
                            """).bind("id", lockedProject).mapValue(Long.class).one()
                    .doOnNext(locked::tryEmitValue).then(release.asMono())).toFuture();

            try {
                assertThat(locked.asMono().block(TIMEOUT)).isEqualTo(lockedProject);
                assertThat(scanDraftsFor(lockedProject, otherProject)).isEmpty();
                assertThat(draftState(lockedProject)).containsEntry("status", "PENDING")
                        .containsEntry("dispatch_attempts", 0);
                detail(lockedProject, owner).expectStatus().isOk().expectBody()
                        .jsonPath("$.data.status").isEqualTo("PROCESSING");
                assertFailedDraft(otherProject);
            } finally {
                release.tryEmitEmpty();
                hold.orTimeout(TIMEOUT.toSeconds(), TimeUnit.SECONDS).join();
            }

            assertThat(scanDraftsFor(lockedProject, otherProject)).isEmpty();
            assertFailedDraft(lockedProject);
            assertFailedDraft(otherProject);
        }

        private long submitWithParsingFailure(String title) {
            long project = projects.create(owner, title, null).block(TIMEOUT);
            ProjectFileFixtures.insertPdf(database, project, "RFP", "rfp.pdf", "UPLOADED");
            UUID proposal = createParsingJob(project, "PROPOSAL", "proposal.pdf");
            projects.completeUploads(owner, project).block(TIMEOUT);
            postResult(PARSE_RESULT, proposal, WORKER_TOKEN, FAILURE).expectStatus().isNoContent();
            return project;
        }

        private void assertFailedDraft(long project) {
            assertThat(draftState(project)).containsEntry("status", "FAILED")
                    .containsEntry("error_code", "DOCUMENT_PARSE_FAILED").containsEntry("dispatch_attempts", 0);
            detail(project, owner).expectStatus().isOk().expectBody()
                    .jsonPath("$.data.status").isEqualTo("FAILED");
        }

        private List<UUID> scanDraftsFor(Long... projectIds) {
            var selectedJobs = database.sql("SELECT job_id FROM project_document_jobs WHERE project_id IN (:projects)")
                    .bind("projects", List.of(projectIds)).mapValue(UUID.class).all().collectList().block(TIMEOUT);
            return documentJobs.claimInitialDrafts(10, 4, TIMEOUT, TIMEOUT)
                    .flatMapIterable(drafts -> drafts)
                    .map(draft -> draft.claim().jobId())
                    .filter(selectedJobs::contains)
                    .collectList().block(TIMEOUT);
        }

        private Map<String, Object> draftState(long project) {
            return database.sql("SELECT job_id, status, error_code, dispatch_attempts FROM project_document_jobs WHERE project_id = :id")
                    .bind("id", project).fetch().one().block(TIMEOUT);
        }

        private UUID completeEmbedding(UUID parsingJob) {
            postResult(PARSE_RESULT, parsingJob, WORKER_TOKEN, SUCCESS).expectStatus().isNoContent();
            UUID embeddingJob = acceptEmbedding(parsingJob);
            postResult(EMBED_RESULT, embeddingJob, WORKER_TOKEN, SUCCESS).expectStatus().isNoContent();
            return embeddingJob;
        }

        private UUID createParsingJob(long project, String fileType, String name) {
            String key = ProjectFileFixtures.insertPdf(database, project, fileType, name, "UPLOADED");
            return database.sql("""
                    INSERT INTO project_file_parsing_jobs(file_id, status, dispatch_attempts)
                    SELECT id, 'PROCESSING', 1 FROM project_files WHERE storage_key = :key
                    RETURNING job_id
                    """).bind("key", key).mapValue(UUID.class).one().block(TIMEOUT);
        }

        private UUID acceptEmbedding(UUID parseJob) {
            return database.sql("""
                    UPDATE project_file_embedding_jobs e SET status = 'PROCESSING', dispatch_attempts = 1
                    FROM project_file_parsing_jobs p WHERE p.job_id = :job AND e.file_id = p.file_id
                    RETURNING e.job_id
                    """).bind("job", parseJob).mapValue(UUID.class).one().block(TIMEOUT);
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
            assertThat(database.sql("SELECT type FROM user_notifications WHERE project_id=:p AND user_id=:u")
                    .bind("p", project).bind("u", owner).mapValue(String.class).all().collectList().block(TIMEOUT))
                    .containsExactly("PROJECT_ANALYSIS_DONE");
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

    @Nested
    @DisplayName("POST /api/internal/file-parsing-jobs/{jobId}/result · 파일 파싱 결과")
    class FileParsingResult {
        private static final String PATH = "/api/internal/file-parsing-jobs/{jobId}/result";

        @Test
        @DisplayName("성공 콜백 선도착 · 재전송 → 204, 늦은 202·다른 파일·프로젝트 상태 보존")
        void preservesEarlySuccess() {
            long project = createProject("UPLOADING");
            var claim = createFileJob(project, "first.pdf", "PENDING", 1);
            var other = createFileJob(project, "second.pdf", "PENDING", 0);
            postResult(PATH, claim.jobId(), WORKER_TOKEN, SUCCESS).expectStatus().isNoContent();

            assertThat(fileJobs.recordAcceptance(claim, true).block(TIMEOUT)).isZero();
            var saved = resultRow(claim.jobId());
            assertThat(saved).containsEntry("status", "SUCCEEDED").containsEntry("error_code", null);
            postResult(PATH, claim.jobId(), WORKER_TOKEN, SUCCESS).expectStatus().isNoContent();
            postResult(PATH, claim.jobId(), WORKER_TOKEN, FAILURE).expectStatus().isEqualTo(409);
            assertThat(resultRow(claim.jobId())).isEqualTo(saved);
            assertThat(resultRow(other.jobId())).containsEntry("status", "PENDING");
            detail(project, owner).expectStatus().isOk().expectBody().jsonPath("$.data.status").isEqualTo("UPLOADING");
        }

        @Test
        @DisplayName("실패 통지 → 같은 오류 코드 재전송은 204, 다른 오류 코드는 409")
        void comparesFailureCode() {
            var job = createFileJob(createProject("UPLOADING"), "failed.pdf", "PROCESSING", 1).jobId();
            postResult(PATH, job, WORKER_TOKEN, Map.of("status", "FAILED")).expectStatus().isBadRequest();
            postResult(PATH, job, WORKER_TOKEN, Map.of("status", "SUCCEEDED", "errorCode", "E"))
                    .expectStatus().isBadRequest();
            postResult(PATH, job, WORKER_TOKEN, FAILURE).expectStatus().isNoContent();
            postResult(PATH, job, WORKER_TOKEN, FAILURE).expectStatus().isNoContent();
            postResult(PATH, job, WORKER_TOKEN, Map.of("status", "FAILED", "errorCode", "OTHER"))
                    .expectStatus().isEqualTo(409);
            assertThat(resultRow(job)).containsEntry("status", "FAILED").containsEntry("error_code", "DOCUMENT_PARSE_FAILED");
        }

        @Test
        @DisplayName("토큰 누락·사용자 JWT는 401, 미전송 작업은 409, 없는 작업은 404")
        void rejectsInvalidCallerOrJob() {
            var job = createFileJob(createProject("UPLOADING"), "reserved.pdf", "PENDING", 0).jobId();
            postResult(PATH, job, null, SUCCESS).expectStatus().isUnauthorized();
            postResult(PATH, job, jwt.createAccessToken(owner, 0), SUCCESS).expectStatus().isUnauthorized();
            postResult(PATH, job, WORKER_TOKEN, SUCCESS).expectStatus().isEqualTo(409);
            postResult(PATH, UUID.randomUUID(), WORKER_TOKEN, SUCCESS).expectStatus().isNotFound();
        }

        @Test
        @DisplayName("숫자 상태와 숫자 문자열 → 400, 기존 작업 보존")
        void rejectsNumericStatus() {
            var job = createFileJob(createProject("UPLOADING"), "status.pdf", "PROCESSING", 1).jobId();
            var before = resultRow(job);
            for (Object status : List.of(2, "2")) {
                postResult(PATH, job, WORKER_TOKEN, Map.of("status", status)).expectStatus().isBadRequest();
                assertThat(resultRow(job)).isEqualTo(before);
            }
        }

        @Test
        @DisplayName("파일 작업 잠금 만료 → 503과 기존 행 보존, 해제 후 같은 콜백은 204")
        void retriesAfterFileLockTimeout() {
            var job = createFileJob(createProject("UPLOADING"), "locked.pdf", "PENDING", 1).jobId();
            var before = resultRow(job);
            whileFileLocked(job, pid -> {
                postResult(PATH, job, WORKER_TOKEN, FAILURE).expectStatus().isEqualTo(503);
                assertThat(resultRow(job)).isEqualTo(before);
            });
            postResult(PATH, job, WORKER_TOKEN, FAILURE).expectStatus().isNoContent();
            assertThat(resultRow(job)).containsEntry("error_code", "DOCUMENT_PARSE_FAILED");
        }

        @Nested
        @DisplayName("서버 기동 직후 파일 파싱 콜백")
        @TestPropertySource(properties = "app.document-jobs.callback-token=cold-callback-test-token")
        class FirstCallbacks {
            @Test
            @DisplayName("서로 다른 파일의 최초 성공 콜백 두 건 → 둘 다 204, 두 작업 모두 성공")
            void acceptsBothFirstCallbacks(@LocalServerPort int freshPort) throws Exception {
                var http = TestHttp.client(freshPort, TIMEOUT);
                var project = createProject("UPLOADING");
                var first = createFileJob(project, "first.pdf", "PROCESSING", 1).jobId();
                var second = createFileJob(project, "second.pdf", "PROCESSING", 1).jobId();
                var gate = new CyclicBarrier(2);
                try (var workers = Executors.newFixedThreadPool(2)) {
                    var responses = Stream.of(first, second).map(job -> workers.submit(() -> {
                        gate.await(TIMEOUT.toSeconds(), TimeUnit.SECONDS);
                        return http.post().uri(PATH, job)
                                .headers(h -> h.setBearerAuth("cold-callback-test-token"))
                                .contentType(MediaType.APPLICATION_JSON).bodyValue(SUCCESS)
                                .exchange().expectBody().returnResult().getStatus().value();
                    })).toList();
                    for (var response : responses) {
                        assertThat(response.get(TIMEOUT.toSeconds(), TimeUnit.SECONDS)).isEqualTo(204);
                    }
                }
                assertThat(resultRow(first)).containsEntry("status", "SUCCEEDED");
                assertThat(resultRow(second)).containsEntry("status", "SUCCEEDED");
            }
        }

        @Nested
        @DisplayName("파일 파싱 결과 콜백 경합")
        @TestPropertySource(properties = "app.document-jobs.lock-timeout-ms=30000")
        class ConcurrentCallbacks {
            private WebTestClient raceClient;

            @BeforeEach
            void connectToRaceServer(@LocalServerPort int racePort) {
                // 두 요청의 잠금 대기를 관찰하는 10초보다 DB 잠금과 HTTP 응답을 더 오래 기다린다.
                raceClient = TestHttp.client(racePort, Duration.ofSeconds(40));
            }

            @ParameterizedTest(name = "{0}")
            @MethodSource("com.ptssam.backendapi.domain.projects.DocumentJobHttpIntegrationTest#competingResults")
            @DisplayName("같은 파일 행에서 대기하는 두 콜백 → 먼저 확정된 결과 보존")
            void serializesConcurrentCallbacks(Map<String, String> other) {
                var job = createFileJob(createProject("UPLOADING"), "race.pdf", "PROCESSING", 1).jobId();
                var successResponse = new CompletableFuture<Integer>();
                var otherResponse = new CompletableFuture<Integer>();
                whileFileLocked(job, pid -> {
                    successResponse.completeAsync(() -> callbackStatus(job, SUCCESS));
                    // 두 번째 콜백이 첫 번째 콜백 뒤에서 대기하는 간접 차단까지 확인한다.
                    var blocked = database.sql("""
                            WITH RECURSIVE blocked(pid) AS (
                                SELECT CAST(:holder AS integer)
                                UNION
                                SELECT a.pid FROM pg_stat_activity a JOIN blocked b
                                    ON b.pid = ANY(pg_blocking_pids(a.pid))
                                WHERE a.datname = current_database() AND a.wait_event_type = 'Lock'
                            )
                            SELECT count(*) - 1 FROM blocked
                            """).bind("holder", pid).mapValue(Long.class).one();
                    // 첫 요청이 DB까지 도달한 뒤 두 번째 요청을 같은 잠금에 대기시킨다.
                    assertThat(blocked.filter(n -> n == 1)
                            .repeatWhenEmpty(repeats -> repeats.delayElements(Duration.ofMillis(20)))
                            .block(TIMEOUT)).isEqualTo(1L);
                    otherResponse.completeAsync(() -> callbackStatus(job, other));
                    assertThat(blocked.filter(n -> n == 2)
                            .repeatWhenEmpty(repeats -> repeats.delayElements(Duration.ofMillis(20)))
                            .block(TIMEOUT)).isEqualTo(2L);
                });
                int first = successResponse.orTimeout(TIMEOUT.toSeconds(), java.util.concurrent.TimeUnit.SECONDS).join();
                int second = otherResponse.orTimeout(TIMEOUT.toSeconds(), java.util.concurrent.TimeUnit.SECONDS).join();
                if (SUCCESS.equals(other)) {
                    assertThat(List.of(first, second)).containsExactly(204, 204);
                } else {
                    assertThat(List.of(first, second)).containsExactlyInAnyOrder(204, 409);
                }
                var winner = first == 204 ? SUCCESS : other;
                assertThat(resultRow(job)).containsEntry("status", winner.get("status"))
                        .containsEntry("error_code", winner.get("errorCode"));
            }

            private int callbackStatus(UUID job, Map<String, String> body) {
                return raceClient.post().uri(PATH, job).headers(h -> h.setBearerAuth(WORKER_TOKEN))
                        .contentType(MediaType.APPLICATION_JSON).bodyValue(body).exchange()
                        .expectBody().returnResult().getStatus().value();
            }
        }

        @Test
        @DisplayName("미지정·비종료 상태와 65자 오류 코드는 400, 64자 오류 코드는 허용")
        void validatesBoundaries() {
            var job = createFileJob(createProject("UPLOADING"), "boundary.pdf", "PROCESSING", 1).jobId();
            var before = resultRow(job);
            postResult(PATH, job, WORKER_TOKEN, Map.of()).expectStatus().isBadRequest();
            postResult(PATH, job, WORKER_TOKEN, Map.of("status", "PENDING")).expectStatus().isBadRequest();
            postResult(PATH, job, WORKER_TOKEN, Map.of("status", "FAILED", "errorCode", "A".repeat(65)))
                    .expectStatus().isBadRequest();
            assertThat(resultRow(job)).isEqualTo(before);
            postResult(PATH, job, WORKER_TOKEN, Map.of("status", "FAILED", "errorCode", "A".repeat(64)))
                    .expectStatus().isNoContent();
        }

        @Test
        @DisplayName("이전 버전의 원인 미상 실패 행 → 뒤늦은 실패 통지는 409, 기존 값 유지")
        void preservesLegacyFailure() {
            var job = createFileJob(createProject("UPLOADING"), "legacy.pdf", "FAILED", 1).jobId();
            var before = resultRow(job);
            postResult(PATH, job, WORKER_TOKEN, FAILURE).expectStatus().isEqualTo(409);
            assertThat(resultRow(job)).isEqualTo(before);
        }

        @Test
        @DisplayName("워커 토큰은 결과 GET에서 401, 인접 POST는 일반 CSRF 검사 적용")
        void limitsWorkerAuthenticationToResultPost() {
            var job = UUID.randomUUID();
            client.get().uri(PATH, job).headers(h -> h.setBearerAuth(WORKER_TOKEN))
                    .exchange().expectStatus().isUnauthorized();
            postResult(PATH + "/extra", job, WORKER_TOKEN, SUCCESS).expectStatus().isForbidden();
        }

        private void whileFileLocked(UUID job, IntConsumer check) {
            var locked = Sinks.<Integer>one();
            var release = Sinks.<Void>one();
            var hold = TransactionalOperator.create(transactions).transactional(
                    database.sql("SELECT pg_backend_pid() FROM project_file_parsing_jobs WHERE job_id = :id FOR UPDATE")
                            .bind("id", job).mapValue(Integer.class).one().doOnNext(locked::tryEmitValue)
                            .then(release.asMono())).toFuture();
            try {
                check.accept(locked.asMono().block(TIMEOUT));
            } finally {
                release.tryEmitEmpty();
                hold.orTimeout(TIMEOUT.toSeconds(), java.util.concurrent.TimeUnit.SECONDS).join();
            }
        }

        private DocumentJobClaim createFileJob(long project, String name, String status, int attempts) {
            var key = ProjectFileFixtures.insertPdf(database, project, "RFP", name, "UPLOADED");
            return database.sql("""
                    INSERT INTO project_file_parsing_jobs(file_id, status, dispatch_attempts)
                    SELECT id, :status, :attempts FROM project_files WHERE storage_key = :key
                    RETURNING job_id, next_dispatch_at
                    """).bind("key", key).bind("status", status).bind("attempts", attempts)
                    .map((row, metadata) -> new DocumentJobClaim(row.get("job_id", UUID.class), attempts,
                            row.get("next_dispatch_at", java.time.OffsetDateTime.class))).one().block(TIMEOUT);
        }

        private Map<String, Object> resultRow(UUID job) {
            return database.sql("SELECT status, error_code, updated_at FROM project_file_parsing_jobs WHERE job_id = :job")
                    .bind("job", job).fetch().one().block(TIMEOUT);
        }
    }

    private WebTestClient.ResponseSpec callback(UUID jobId, String token, Map<String, String> body) {
        return postResult(CALLBACK, jobId, token, body);
    }

    private WebTestClient.ResponseSpec postResult(String path, UUID jobId, String token, Map<String, ?> body) {
        return client.post().uri(path, jobId).headers(headers -> {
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

    static Stream<Named<Map<String, String>>> competingResults() {
        return Stream.of(Named.of("성공과 성공", SUCCESS), Named.of("성공과 실패", FAILURE));
    }

    static Stream<Named<Boolean>> lockedRowCases() {
        return Stream.of(
                Named.of("프로젝트 행 잠금", true),
                Named.of("분석 작업 행 잠금", false));
    }
}
