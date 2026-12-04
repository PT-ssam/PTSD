package com.ptssam.backendapi.domain.projects;

import com.ptssam.backendapi.domain.projects.dto.InspectedFile;
import com.ptssam.backendapi.domain.projects.entity.DocumentFormat;
import com.ptssam.backendapi.domain.projects.entity.ProjectFileType;
import com.ptssam.backendapi.domain.projects.repository.FileEmbeddingJobRepository;
import com.ptssam.backendapi.domain.projects.repository.FileParsingJobRepository;
import com.ptssam.backendapi.domain.projects.repository.ProjectFileRepository;
import com.ptssam.backendapi.domain.projects.repository.ProjectRepository;
import com.ptssam.backendapi.domain.projects.service.DocumentJobService;
import com.ptssam.backendapi.domain.projects.service.FileEmbeddingCompletionHook;
import com.ptssam.backendapi.domain.projects.service.FileEmbeddingDispatcher;
import com.ptssam.backendapi.domain.projects.service.FileParsingDispatcher;
import com.ptssam.backendapi.domain.projects.service.FileParsingResultReconciler;
import com.ptssam.backendapi.global.config.FileStoragePaths;
import com.ptssam.backendapi.global.security.JwtService;
import com.ptssam.backendapi.support.TestHttp;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpMethod;
import org.springframework.http.MediaType;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.bean.override.mockito.MockitoSpyBean;
import org.springframework.test.context.TestPropertySource;
import org.springframework.test.web.reactive.server.WebTestClient;
import org.springframework.transaction.ReactiveTransactionManager;
import org.springframework.transaction.reactive.TransactionalOperator;
import reactor.core.publisher.Mono;
import reactor.core.publisher.Sinks;
import reactor.netty.DisposableServer;
import reactor.netty.http.server.HttpServer;
import reactor.netty.http.server.HttpServerResponse;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.ObjectMapper;
import tools.jackson.databind.node.ObjectNode;

import java.net.URI;
import java.time.Duration;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.TimeUnit;
import java.util.function.BiFunction;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.doReturn;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.verifyNoMoreInteractions;

@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT, properties = {
        "app.file-embedding.dispatch.enabled=false", "app.document-jobs.lock-timeout-ms=20000",
        "app.document-jobs.callback-token=callback-test", "app.dev-seed.enabled=false"
})
@ActiveProfiles({"local", "test"})
@TestPropertySource("classpath:application-test.properties")
@DisplayName("파일 임베딩 작업 등록·전송·결과 복구")
class FileEmbeddingLifecycleIntegrationTest {
    private static final Duration WAIT = Duration.ofSeconds(12);
    private static final String AI_PATH = "/internal/file-embedding-jobs";
    private static final String RESULT = "/api/internal/file-embedding-jobs/{id}/result";
    private static final String TOKEN = "callback-test";
    private static final Map<String, String> SUCCESS = Map.of("status", "SUCCEEDED");
    private static final Map<String, String> FAILURE = Map.of("status", "FAILED", "errorCode", "EMBEDDING_FAILED");

    @Autowired DatabaseClient db;
    @Autowired ProjectRepository projects;
    @Autowired ObjectMapper mapper;
    @Autowired JwtService jwt;
    @Autowired ProjectFileRepository files;
    @Autowired ReactiveTransactionManager transactions;
    @Autowired FileEmbeddingJobRepository jobs;
    @Autowired FileParsingJobRepository parsingJobs;
    @Autowired DocumentJobService results;
    @MockitoSpyBean FileEmbeddingCompletionHook completion;
    @LocalServerPort int port;

    private record Request(String method, String path, String token, JsonNode body) {}
    private final List<Request> requests = new CopyOnWriteArrayList<>();
    private DisposableServer ai;
    private long owner;
    private long project;
    private long file;
    private UUID parseId;
    private UUID embedId;

    @BeforeEach
    void createProcessingParseJob() {
        owner = db.sql("INSERT INTO users(email,password,name) VALUES (:email,'unused','Owner') RETURNING id")
                .bind("email", UUID.randomUUID() + "@example.invalid").mapValue(Long.class).one().block(WAIT);
        project = db.sql("INSERT INTO projects(user_id,title,status) VALUES (:id,'Embedding','UPLOADING') RETURNING id")
                .bind("id", owner).mapValue(Long.class).one().block(WAIT);
        file = insertUploadedFile("input.pdf");
        // ID가 서로 달라야 인계 시 projectId와 fileId의 순서를 검증할 수 있다.
        if (file == project) file = insertUploadedFile("second.pdf");
        parseId = db.sql("""
                INSERT INTO project_file_parsing_jobs(file_id,status,dispatch_attempts)
                VALUES (:id,'PROCESSING',1) RETURNING job_id
                """).bind("id", file).mapValue(UUID.class).one().block(WAIT);
    }

    private long insertUploadedFile(String name) {
        String key = ProjectFileFixtures.insertPdf(db, project, "RFP", name, "UPLOADED");
        return db.sql("SELECT id FROM project_files WHERE storage_key=:key")
                .bind("key", key).mapValue(Long.class).one().block(WAIT);
    }

    private void registerEmbedding() {
        parseSuccess();
        embedId = (UUID) state().get("job_id");
        assertThat(embedId).isNotNull().isNotEqualTo(parseId);
        assertState("PENDING", 0);
    }

    @Test
    @DisplayName("저장 버전이 바뀌어도 업로드 재시도는 최초 원본 키를 유지한다")
    void retryKeepsTheOriginalStorageVersion() {
        var inspected = new InspectedFile(100, "a".repeat(64), DocumentFormat.PDF);
        var first = new ProjectFileRepository(db, new FileStoragePaths(true, "dev/2026.11.25"), projects)
                .reserve(project, owner, ProjectFileType.PROPOSAL, "original.pdf", inspected, null).block(WAIT);
        var retry = new ProjectFileRepository(db, new FileStoragePaths(true, "dev/2026.11.26"), projects)
                .reserve(project, owner, ProjectFileType.PROPOSAL, "retry.pdf", inspected, null).block(WAIT);
        assertThat(first.storageKey()).matches(
                "dev/2026[.]11[.]25/projects/" + project + "/files/" + first.fileId() + "/[0-9a-f-]{36}/source[.]pdf");
        assertThat(retry).isEqualTo(first);
    }

    @Test
    @DisplayName("임베딩 요청과 인덱스 저장은 원본 UUID 경로의 산출물을 사용한다")
    void sendsAndIndexesUnderTheOriginalStorageDirectory() {
        String root = "dev/2026.11.25/projects/%d/files/%d/%s".formatted(project, file, UUID.randomUUID());
        db.sql("UPDATE project_files SET storage_key=:key WHERE id=:id")
                .bind("key", root + "/source.pdf").bind("id", file).then().block(WAIT);
        registerEmbedding();
        var worker = mockAi((request, response) -> response.status(202).send().then());
        worker.dispatchDueJobs().block(WAIT);
        assertThat(requests).hasSize(1);
        assertThat(requests.getFirst().body().path("docJsonKey").asString())
                .isEqualTo(root + "/file-jobs/v1/parsed/doc.json");
        callback(TOKEN, SUCCESS).expectStatus().isNoContent();
        assertThat(db.sql("SELECT artifact_key FROM project_file_embedding_jobs WHERE job_id=:id")
                .bind("id", embedId).mapValue(String.class).one().block(WAIT))
                .isEqualTo(root + "/file-jobs/v1/embeddings/" + embedId + ".json");
    }

    @AfterEach
    void cleanup() {
        if (ai != null) ai.disposeNow(WAIT);
        db.sql("DELETE FROM project_file_parsing_jobs WHERE file_id=:id").bind("id", file).then()
                .then(db.sql("DELETE FROM project_files WHERE project_id=:id").bind("id", project).then())
                .then(db.sql("DELETE FROM projects WHERE id=:id").bind("id", project).then())
                .then(db.sql("DELETE FROM users WHERE id=:id").bind("id", owner).then()).block(WAIT);
    }

    @Test
    @DisplayName("임베딩 INSERT 실패 시 파싱 성공도 롤백되고 같은 콜백 재시도로 한 건만 등록된다")
    void rollsBackParsingWhenEmbeddingInsertFails() {
        String constraint = "reject_embedding_file_" + file;
        db.sql("ALTER TABLE project_file_embedding_jobs ADD CONSTRAINT " + constraint
                + " CHECK (file_id <> " + file + ")").then().block(WAIT);
        try {
            parseCallback().expectStatus().is5xxServerError();
            assertThat(parseStatus()).isEqualTo("PROCESSING");
            assertThat(state()).isNull();
        } finally {
            db.sql("ALTER TABLE project_file_embedding_jobs DROP CONSTRAINT " + constraint).then().block(WAIT);
        }
        registerEmbedding();
        parseSuccess();
        assertState("PENDING", 0);
    }

    @Test
    @DisplayName("동시에 도착한 파싱 성공 콜백 두 건이 모두 204를 받고 임베딩 작업 한 건을 공유한다")
    void overlappingParseCallbacksRegisterOneJob() {
        var locked = Sinks.<Integer>one();
        var release = Sinks.<Void>empty();
        var hold = TransactionalOperator.create(transactions).transactional(
                db.sql("SELECT pg_backend_pid() FROM project_file_parsing_jobs WHERE job_id=:id FOR UPDATE")
                        .bind("id", parseId).mapValue(Integer.class).one().doOnNext(locked::tryEmitValue)
                        .then(release.asMono())).toFuture();
        List<CompletableFuture<Integer>> responses;
        try (var pool = java.util.concurrent.Executors.newFixedThreadPool(2)) {
            try {
                int holder = locked.asMono().block(WAIT);
                responses = java.util.stream.IntStream.range(0, 2).mapToObj(i ->
                        CompletableFuture.supplyAsync(() -> parseCallback().expectBody()
                                .returnResult().getStatus().value(), pool)).toList();
                // PostgreSQL에서 두 요청 모두 대기 중인지 확인한 뒤 파싱 행을 풀어 준다.
                awaitBlockedTransactions(holder, 2);
            } finally {
                release.tryEmitEmpty();
                hold.orTimeout(WAIT.toSeconds(), TimeUnit.SECONDS).join();
            }
            for (var response : responses) {
                assertThat(response.orTimeout(WAIT.toSeconds(), TimeUnit.SECONDS).join()).isEqualTo(204);
            }
        }
        // one()은 같은 파일에 두 행이 생긴 경우에도 실패한다.
        embedId = (UUID) state().get("job_id");
        assertThat(embedId).isNotNull().isNotEqualTo(parseId);
        assertState("PENDING", 0);
    }

    @Test
    @DisplayName("휴지통에서 파싱 성공 콜백이 반복돼도 임베딩은 한 건만 등록되고 복구 후 전송된다")
    void dispatchesAfterRestoringProjectWithLateParsingCallback() {
        changeProject(HttpMethod.DELETE).expectStatus().isOk();
        registerEmbedding();
        parseSuccess();

        var worker = mockAi((request, response) -> response.status(202).send().then());
        assertPausedThenResumed(worker, List.of());
    }

    @Test
    @DisplayName("AI 조회 응답이 휴지통 이동 뒤 도착하면 임베딩을 보류하고 복구 후 전송한다")
    void dispatchesAfterRestoringProjectWithLateParsingLookup() {
        db.sql("""
                UPDATE project_file_parsing_jobs
                SET next_dispatch_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP - INTERVAL '3 minutes'
                WHERE job_id = :id
                """).bind("id", parseId).then().block(WAIT);

        var lookup = new Request("GET", "/internal/file-parsing-jobs/" + parseId, "Bearer dispatch-test", null);
        var worker = mockAi((request, response) -> {
            if (!request.equals(lookup)) {
                return response.status(202).send().then();
            }
            // 조회를 받은 다음 삭제를 커밋해야, 이미 선점된 결과가 휴지통에서 반영된다.
            return db.sql("UPDATE projects SET deleted_at = CURRENT_TIMESTAMP WHERE id = :id")
                    .bind("id", project).then()
                    .then(Mono.defer(() -> response.header(HttpHeaders.CONTENT_TYPE, MediaType.APPLICATION_JSON_VALUE)
                            .sendString(Mono.just(mapper.createObjectNode().put("jobId", parseId.toString())
                                    .put("projectId", Long.toString(project)).put("fileId", Long.toString(file))
                                    .put("status", "SUCCEEDED").toString())).then()));
        });
        URI endpoint = URI.create("ws://127.0.0.1:" + ai.port());
        var parsingDispatcher = new FileParsingDispatcher(parsingJobs, endpoint, "dispatch-test");
        new FileParsingResultReconciler(parsingJobs, results, parsingDispatcher, endpoint, "dispatch-test")
                .recover().block(WAIT);

        assertThat(state()).isNotNull();
        embedId = (UUID) state().get("job_id");
        assertPausedThenResumed(worker, List.of(lookup));
    }

    @Test
    @DisplayName("휴지통에 있는 프로젝트라도 취소된 파일은 임베딩 작업을 만들지 않는다")
    void doesNotQueueEmbeddingForCancelledFileInTrash() {
        deleteFile();
        changeProject(HttpMethod.DELETE).expectStatus().isOk();
        parseSuccess();

        assertThat(parseStatus()).isEqualTo("SUCCEEDED");
        assertThat(state()).isNull();
    }

    @Test
    @DisplayName("파싱 성공 재통지 후 같은 임베딩 작업을 전송하고 AI 콜백 없이 조회로 성공을 확정한다")
    void reconcilesAcceptedEmbedding() {
        registerEmbedding();
        parseSuccess();
        assertState("PENDING", 0);
        var worker = mockAi((request, response) -> request.method().equals("POST")
                ? response.status(202).send().then() : replySuccess(response));

        worker.dispatchDueJobs().block(WAIT);
        assertState("PROCESSING", 1);
        makeDue();
        worker.reconcileDueJobs().block(WAIT);
        assertState("SUCCEEDED", 1);
        makeDue();
        worker.runDueJobs().block(WAIT);
        assertThat(requests).containsExactly(expectedPost(), expectedGet());
        assertSingleHandoff();
    }

    @Test
    @DisplayName("인증된 임베딩 성공 콜백은 DB의 작업·파일·프로젝트를 한 번만 성공 처리에 전달한다")
    void callbackHandsOffOnce() {
        registerEmbedding();
        var worker = mockAi((request, response) -> response.status(202).send().then());
        worker.dispatchDueJobs().block(WAIT);
        callback(TOKEN, SUCCESS).expectStatus().isNoContent();
        callback(TOKEN, SUCCESS).expectStatus().isNoContent();
        assertState("SUCCEEDED", 1);
        assertThat(requests).containsExactly(expectedPost());
        assertSingleHandoff();
    }

    @ParameterizedTest(name = "{0}")
    @CsvSource({"인증 콜백, true", "AI 결과 조회, false"})
    @DisplayName("성공 처리 실패는 종료 갱신까지 롤백하고 같은 결과를 재시도하면 인계를 완료한다")
    void handoffFailureRollsBackTerminalTransition(String description, boolean fromCallback) {
        registerEmbedding();
        var worker = mockAi((request, response) -> request.method().equals("POST")
                ? response.status(202).send().then() : replySuccess(response));
        worker.dispatchDueJobs().block(WAIT);
        doReturn(Mono.error(new IllegalStateException("인계 실패 주입"))).doCallRealMethod()
                .when(completion).onFirstSuccess(embedId, file, project);
        if (fromCallback) {
            callback(TOKEN, SUCCESS).expectStatus().is5xxServerError();
        } else {
            makeDue();
            worker.reconcileDueJobs().block(WAIT);
        }
        assertState("PROCESSING", 1);
        if (fromCallback) {
            callback(TOKEN, SUCCESS).expectStatus().isNoContent();
        } else {
            makeDue();
            worker.reconcileDueJobs().block(WAIT);
        }
        assertState("SUCCEEDED", 1);
        verify(completion, times(2)).onFirstSuccess(embedId, file, project);
        verifyNoMoreInteractions(completion);
    }

    @Test
    @DisplayName("조회 응답 한 건과 성공 콜백 두 건이 같은 행을 기다려도 성공 인계는 한 번만 수행한다")
    void lookupRacesDuplicateCallback() {
        registerEmbedding();
        var received = Sinks.<Void>empty();
        var reply = Sinks.<Void>empty();
        var worker = mockAi((request, response) -> {
            if (request.method().equals("POST")) return response.status(202).send().then();
            received.tryEmitEmpty();
            return reply.asMono().then(Mono.defer(() -> replySuccess(response)));
        });
        worker.dispatchDueJobs().block(WAIT);
        makeDue();
        var recovery = worker.reconcileDueJobs().toFuture();
        received.asMono().block(WAIT);
        var locked = Sinks.<Integer>one();
        var release = Sinks.<Void>empty();
        var hold = TransactionalOperator.create(transactions).transactional(
                db.sql("SELECT pg_backend_pid() FROM project_file_embedding_jobs WHERE job_id=:id FOR UPDATE")
                        .bind("id", embedId).mapValue(Integer.class).one().doOnNext(locked::tryEmitValue)
                        .then(release.asMono())).toFuture();
        try (var pool = java.util.concurrent.Executors.newFixedThreadPool(2)) {
            List<CompletableFuture<Integer>> callbacks;
            try {
                int holder = locked.asMono().block(WAIT);
                reply.tryEmitEmpty();
                callbacks = java.util.stream.IntStream.range(0, 2).mapToObj(i ->
                        CompletableFuture.supplyAsync(() -> callback(TOKEN, SUCCESS)
                                .expectBody().returnResult().getStatus().value(), pool)).toList();
                awaitBlockedTransactions(holder, 3);
            } finally {
                release.tryEmitEmpty();
                hold.orTimeout(WAIT.toSeconds(), TimeUnit.SECONDS).join();
            }
            recovery.orTimeout(WAIT.toSeconds(), TimeUnit.SECONDS).join();
            for (var response : callbacks) {
                assertThat(response.orTimeout(WAIT.toSeconds(), TimeUnit.SECONDS).join()).isEqualTo(204);
            }
        }
        assertState("SUCCEEDED", 1);
        assertThat(requests).containsExactly(expectedPost(), expectedGet());
        assertSingleHandoff();
    }

    @ParameterizedTest(name = "{0}")
    @CsvSource({"시도 번호만 변경, true", "예약 시각만 변경, false"})
    @DisplayName("선점이 바뀐 뒤 도착한 성공 응답은 무시하고 최신 조회만 성공을 인계한다")
    void staleLookupCannotHandOff(String description, boolean changeAttempt) {
        registerEmbedding();
        var worker = mockAi((request, response) -> {
            if (request.method().equals("POST")) return response.status(202).send().then();
            if (requests.size() != 2) return replySuccess(response);
            // 첫 GET이 리스를 획득한 후 응답하기 전에 한 필드만 바꿔 두 조건을 독립 검증한다.
            String assignment = changeAttempt ? "dispatch_attempts=dispatch_attempts+1"
                    : "next_dispatch_at=next_dispatch_at+interval '1 minute'";
            return db.sql("UPDATE project_file_embedding_jobs SET " + assignment + " WHERE job_id=:id")
                    .bind("id", embedId).then().then(Mono.defer(() -> replySuccess(response)));
        });
        worker.dispatchDueJobs().block(WAIT);
        makeDue();
        worker.reconcileDueJobs().block(WAIT);
        int attempts = changeAttempt ? 2 : 1;
        assertState("PROCESSING", attempts);
        assertNoHandoff();
        makeDue();
        worker.reconcileDueJobs().block(WAIT);
        assertState("SUCCEEDED", attempts);
        assertThat(requests).containsExactly(expectedPost(), expectedGet(), expectedGet());
        assertSingleHandoff();
    }

    private void assertSingleHandoff() {
        verify(completion).onFirstSuccess(embedId, file, project);
        verifyNoMoreInteractions(completion);
        assertThat(db.sql("""
                SELECT p.status::text = 'UPLOADING' AND NOT EXISTS (
                    SELECT 1 FROM persona_sets s JOIN persona_generation_jobs j USING (persona_set_id)
                    WHERE s.project_id=p.id
                ) FROM projects p WHERE p.id=:id
                """).bind("id", project).mapValue(Boolean.class).one().block(WAIT)).isTrue();
    }

    private void assertNoHandoff() {
        verifyNoInteractions(completion);
    }

    private void awaitBlockedTransactions(int holder, int expectedCount) {
        var waiters = db.sql("""
                WITH RECURSIVE blocked(pid) AS (
                    SELECT CAST(:holder AS integer)
                    UNION
                    SELECT a.pid FROM pg_stat_activity a JOIN blocked b
                        ON b.pid = ANY(pg_blocking_pids(a.pid))
                    WHERE a.datname = current_database()
                )
                SELECT count(*) - 1 FROM blocked
                """).bind("holder", holder).mapValue(Long.class).one();
        assertThat(waiters.filter(n -> n == expectedCount)
                .repeatWhenEmpty(retry -> retry.delayElements(Duration.ofMillis(20))).block(WAIT)).isEqualTo(expectedCount);
    }

    @Test
    @DisplayName("AI가 접수하고 202 응답이 유실되면 같은 작업 ID와 본문으로 재전송한다")
    void retriesLostAcceptance() {
        registerEmbedding();
        var worker = mockAi((request, response) -> requests.size() == 1
                ? Mono.never() : response.status(202).send().then());
        worker.dispatchDueJobs().block(WAIT);
        assertState("PENDING", 1);
        makeDue();
        worker.dispatchDueJobs().block(WAIT);
        assertThat(requests).containsExactly(expectedPost(), expectedPost());
        assertState("PROCESSING", 2);
    }

    @Test
    @DisplayName("파싱 완료 후 삭제된 파일은 임베딩 요청을 보내지 않는다")
    void skipsDeletedFile() {
        registerEmbedding();
        var worker = mockAi((request, response) -> response.status(202).send().then());
        deleteFile();
        worker.runDueJobs().block(WAIT);
        assertThat(requests).isEmpty();
        assertState("PENDING", 0);
    }

    @Test
    @DisplayName("임베딩 접수 후 삭제된 파일은 결과를 조회하지 않는다")
    void skipsDeletedFileAtLookup() {
        registerEmbedding();
        var worker = mockAi((request, response) -> response.status(202).send().then());
        worker.dispatchDueJobs().block(WAIT);
        deleteFile();
        makeDue();
        worker.reconcileDueJobs().block(WAIT);
        assertThat(requests).containsExactly(expectedPost());
        assertState("PROCESSING", 1);
    }

    @Test
    @DisplayName("서비스 토큰으로 받은 실패 결과는 동일 재통지만 허용하고 충돌 시 원래 오류를 유지한다")
    void authenticatesAndDeduplicatesCallbacks() {
        registerEmbedding();
        var worker = mockAi((request, response) -> response.status(202).send().then());
        worker.dispatchDueJobs().block(WAIT);
        callback(null, FAILURE).expectStatus().isUnauthorized();
        callback("wrong-token", FAILURE).expectStatus().isUnauthorized();
        callback(jwt.createAccessToken(owner, 0), FAILURE).expectStatus().isUnauthorized();
        assertState("PROCESSING", 1);
        callback(TOKEN, FAILURE).expectStatus().isNoContent();
        callback(TOKEN, FAILURE).expectStatus().isNoContent();
        callback(TOKEN, Map.of("status", "FAILED", "errorCode", "OTHER")).expectStatus().isEqualTo(409);
        callback(TOKEN, SUCCESS).expectStatus().isEqualTo(409);
        assertState("FAILED", 1);
        assertThat(state()).containsEntry("error_code", "EMBEDDING_FAILED");
        assertNoHandoff();
    }

    @Test
    @DisplayName("접수 후 일반 404는 처리를 유지하고 AI의 작업 유실 응답만 최종 실패로 확정한다")
    void distinguishesLostJobFromProxyNotFound() {
        registerEmbedding();
        var worker = mockAi((request, response) -> switch (requests.size()) {
            case 1 -> response.status(202).send().then();
            case 2 -> response.status(404).send().then();
            default -> missingJob(response);
        });
        worker.dispatchDueJobs().block(WAIT);
        makeDue();
        worker.reconcileDueJobs().block(WAIT);
        assertState("PROCESSING", 1);
        assertThat(state()).containsEntry("error_code", null);
        makeDue();
        worker.reconcileDueJobs().block(WAIT);
        assertState("FAILED", 1);
        assertThat(state()).containsEntry("error_code", "AI_JOB_LOST");
        makeDue();
        worker.runDueJobs().block(WAIT);
        assertThat(requests).containsExactly(expectedPost(), expectedGet(), expectedGet());
    }

    @Test
    @DisplayName("접수 미확인 재시도 소진 후 일반 404는 대기하고 AI의 작업 없음 응답에만 같은 ID로 재전송한다")
    void redispatchesMissingUnconfirmedJob() {
        registerEmbedding();
        var worker = mockAi((request, response) -> switch (requests.size()) {
            case 1, 2, 3, 4 -> response.status(503).send().then();
            case 5 -> response.status(404).send().then();
            case 6 -> missingJob(response);
            default -> response.status(202).send().then();
        });
        for (int attempt = 1; attempt <= 4; attempt++) {
            makeDue();
            worker.dispatchDueJobs().block(WAIT);
            assertState("PENDING", attempt);
        }
        makeDue();
        worker.reconcileDueJobs().block(WAIT);
        assertState("PENDING", 4);
        makeDue();
        worker.reconcileDueJobs().block(WAIT);
        assertState("PROCESSING", 4);
        assertThat(requests).containsExactly(expectedPost(), expectedPost(), expectedPost(), expectedPost(),
                expectedGet(), expectedGet(), expectedPost());
    }

    @ParameterizedTest(name = "{0}")
    @DisplayName("식별자 불일치 또는 상태와 오류 코드가 모순인 AI 응답은 확정하지 않는다")
    @CsvSource({
            "작업 ID 불일치, jobId, 00000000-0000-0000-0000-000000000000",
            "프로젝트 ID 불일치, projectId, -1",
            "파일 ID 불일치, fileId, -1",
            "성공 결과에 오류 코드 포함, errorCode, UNEXPECTED",
            "실패 결과에 오류 코드 누락, status, FAILED"
    })
    void rejectsInvalidLookup(String description, String field, String value) {
        registerEmbedding();
        var worker = mockAi((request, response) -> {
            if (request.method().equals("POST")) return response.status(202).send().then();
            var result = successLookup().put(field, value);
            return response.header(HttpHeaders.CONTENT_TYPE, MediaType.APPLICATION_JSON_VALUE)
                    .sendString(Mono.just(result.toString())).then();
        });
        worker.dispatchDueJobs().block(WAIT);
        makeDue();
        worker.reconcileDueJobs().block(WAIT);
        assertThat(requests).containsExactly(expectedPost(), expectedGet());
        assertState("PROCESSING", 1);
        assertThat(state()).containsEntry("error_code", null);
        assertNoHandoff();
    }

    private Mono<Void> missingJob(HttpServerResponse response) {
        return response.status(404).header(HttpHeaders.CONTENT_TYPE, MediaType.APPLICATION_JSON_VALUE)
                .sendString(Mono.just("{\"error\":{\"code\":\"JOB_NOT_FOUND\"}}")).then();
    }

    @Test
    @DisplayName("파일 취소가 잠근 행에서 콜백이 대기하면 취소 커밋 후 404를 반환하고 작업을 되살리지 않는다")
    void callbackRacingFileCancellation() {
        registerEmbedding();
        var worker = mockAi((request, response) -> response.status(202).send().then());
        worker.dispatchDueJobs().block(WAIT);
        var locked = Sinks.<Integer>one();
        var release = Sinks.<Void>empty();
        var cancel = TransactionalOperator.create(transactions).transactional(
                files.cancelFile(project, file)
                        .then(files.deleteParsingJob(project, file))
                        .then(db.sql("SELECT pg_backend_pid()").mapValue(Integer.class).one())
                        .doOnNext(locked::tryEmitValue)
                        .then(release.asMono())).toFuture();
        CompletableFuture<Integer> callback;
        try {
            int holder = locked.asMono().block(WAIT);
            callback = CompletableFuture.supplyAsync(() -> callback(TOKEN, SUCCESS)
                    .expectBody().returnResult().getStatus().value());
            var blocked = db.sql("""
                    SELECT EXISTS (SELECT 1 FROM pg_stat_activity
                    WHERE datname=current_database() AND :pid = ANY(pg_blocking_pids(pid)))
                    """).bind("pid", holder).mapValue(Boolean.class).one();
            assertThat(blocked.filter(Boolean::booleanValue)
                    .repeatWhenEmpty(retry -> retry.delayElements(Duration.ofMillis(20))).block(WAIT)).isTrue();
        } finally {
            release.tryEmitEmpty();
            cancel.orTimeout(WAIT.toSeconds(), TimeUnit.SECONDS).join();
        }
        assertThat(callback.orTimeout(WAIT.toSeconds(), TimeUnit.SECONDS).join()).isEqualTo(404);
        assertThat(parseStatus()).isNull();
        assertThat(state()).isNull();
        assertThat(db.sql("SELECT deleted_at IS NOT NULL FROM project_files WHERE id=:id")
                .bind("id", file).mapValue(Boolean.class).one().block(WAIT)).isTrue();
    }

    @Test
    @DisplayName("취소가 파일 행만 잠근 동안 콜백은 204로 완료되고 작업 삭제 커밋 후 재통지는 404다")
    void callbackCanFinishWhileCancellationHoldsOnlyTheFileLock() {
        registerEmbedding();
        var worker = mockAi((request, response) -> response.status(202).send().then());
        worker.dispatchDueJobs().block(WAIT);
        var fileLocked = Sinks.<Long>one();
        var allowJobDeletion = Sinks.<Void>empty();
        var cancel = TransactionalOperator.create(transactions).transactional(
                files.cancelFile(project, file)
                        .doOnNext(fileLocked::tryEmitValue)
                        .then(allowJobDeletion.asMono())
                        .then(files.deleteParsingJob(project, file))).toFuture();
        try {
            assertThat(fileLocked.asMono().block(WAIT)).isEqualTo(1L);
            callback(TOKEN, SUCCESS).expectStatus().isNoContent();
            assertState("SUCCEEDED", 1);
        } finally {
            allowJobDeletion.tryEmitEmpty();
            cancel.orTimeout(WAIT.toSeconds(), TimeUnit.SECONDS).join();
        }
        callback(TOKEN, SUCCESS).expectStatus().isNotFound();
        assertThat(parseStatus()).isNull();
        assertThat(state()).isNull();
    }

    private void deleteFile() {
        db.sql("UPDATE project_files SET deleted_at=CURRENT_TIMESTAMP WHERE id=:id")
                .bind("id", file).then().block(WAIT);
    }

    private void assertPausedThenResumed(FileEmbeddingDispatcher worker, List<Request> previousRequests) {
        assertState("PENDING", 0);
        worker.runDueJobs().block(WAIT);
        assertThat(requests).containsExactlyElementsOf(previousRequests);
        assertState("PENDING", 0);

        changeProject(HttpMethod.POST).expectStatus().isOk()
                .expectBody().jsonPath("$.data.projectId").isEqualTo(Long.toString(project));
        worker.dispatchDueJobs().block(WAIT);
        assertState("PROCESSING", 1);
        assertThat(requests).hasSize(previousRequests.size() + 1);
        assertThat(requests.getLast()).isEqualTo(expectedPost());
    }

    private WebTestClient.ResponseSpec changeProject(HttpMethod method) {
        var client = TestHttp.client(port, WAIT);
        var csrf = client.get().uri("/api/user/csrf").exchange().expectStatus().isOk().expectBody().returnResult();
        var token = mapper.readTree(csrf.getResponseBody()).path("data");
        var path = "/api/project/" + project + (method == HttpMethod.POST ? "/restore" : "");
        return client.method(method).uri(path)
                .headers(h -> h.setBearerAuth(jwt.createAccessToken(owner, 0)))
                .cookie("XSRF-TOKEN", csrf.getResponseCookies().getFirst("XSRF-TOKEN").getValue())
                .header(token.path("headerName").asString(), token.path("token").asString()).exchange();
    }

    private String parseStatus() {
        return db.sql("SELECT status FROM project_file_parsing_jobs WHERE job_id=:id")
                .bind("id", parseId).mapValue(String.class).one().block(WAIT);
    }

    private void parseSuccess() {
        parseCallback().expectStatus().isNoContent();
    }

    private WebTestClient.ResponseSpec parseCallback() {
        return TestHttp.client(port, WAIT).post().uri("/api/internal/file-parsing-jobs/{id}/result", parseId)
                .headers(h -> h.setBearerAuth(TOKEN)).contentType(MediaType.APPLICATION_JSON).bodyValue(SUCCESS)
                .exchange();
    }

    private WebTestClient.ResponseSpec callback(String token, Map<String, String> result) {
        return TestHttp.client(port, WAIT).post().uri(RESULT, embedId)
                .headers(h -> { if (token != null) h.setBearerAuth(token); })
                .contentType(MediaType.APPLICATION_JSON).bodyValue(result).exchange();
    }

    private Map<String, Object> state() {
        return db.sql("""
                SELECT job_id, file_id, status, error_code, dispatch_attempts
                FROM project_file_embedding_jobs WHERE file_id=:id
                """).bind("id", file).fetch().one().block(WAIT);
    }

    private void assertState(String status, int attempts) {
        assertThat(parseStatus()).isEqualTo("SUCCEEDED");
        assertThat(state()).containsEntry("file_id", file).containsEntry("job_id", embedId)
                .containsEntry("status", status).containsEntry("dispatch_attempts", attempts);
    }

    private void makeDue() {
        db.sql("UPDATE project_file_embedding_jobs SET next_dispatch_at=CURRENT_TIMESTAMP WHERE job_id=:id")
                .bind("id", embedId).then().block(WAIT);
    }

    private Request expectedPost() {
        return new Request("POST", AI_PATH, "Bearer dispatch-test", mapper.valueToTree(Map.of(
                "jobId", embedId.toString(), "projectId", Long.toString(project), "fileId", Long.toString(file))));
    }

    private Request expectedGet() {
        return new Request("GET", AI_PATH + "/" + embedId, "Bearer dispatch-test", null);
    }

    private ObjectNode successLookup() {
        return mapper.createObjectNode().put("jobId", embedId.toString()).put("projectId", Long.toString(project))
                .put("fileId", Long.toString(file)).put("status", "SUCCEEDED");
    }

    private Mono<Void> replySuccess(HttpServerResponse response) {
        return response.header(HttpHeaders.CONTENT_TYPE, MediaType.APPLICATION_JSON_VALUE)
                .sendString(Mono.just(successLookup().toString())).then();
    }

    private FileEmbeddingDispatcher mockAi(BiFunction<Request, HttpServerResponse, Mono<Void>> handle) {
        ai = HttpServer.create().host("127.0.0.1").port(0).handle((req, res) ->
                req.receive().aggregate().asString().defaultIfEmpty("").flatMap(body -> {
                    var request = new Request(req.method().name(), req.uri(), req.requestHeaders().get(HttpHeaders.AUTHORIZATION),
                            body.isEmpty() ? null : mapper.readTree(body));
                    requests.add(request);
                    return handle.apply(request, res);
                })).bindNow(WAIT);
        return new FileEmbeddingDispatcher(jobs, results, URI.create("ws://127.0.0.1:" + ai.port()), "dispatch-test");
    }
}
