package com.ptssam.backendapi.domain.projects;

import com.ptssam.backendapi.domain.projects.dto.DocumentJobClaim;
import com.ptssam.backendapi.domain.projects.dto.DocumentJobResult;
import com.ptssam.backendapi.domain.projects.entity.DocumentJobStatus;
import com.ptssam.backendapi.domain.projects.repository.FileParsingJobRepository;
import com.ptssam.backendapi.domain.projects.service.DocumentJobService;
import com.ptssam.backendapi.domain.projects.service.FileParsingResultReconciler;
import com.ptssam.backendapi.domain.projects.service.FileParsingDispatcher;
import io.r2dbc.spi.ConnectionFactory;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.provider.CsvSource;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.context.bean.override.mockito.MockitoSpyBean;
import tools.jackson.databind.ObjectMapper;
import org.springframework.core.io.ClassPathResource;
import org.springframework.r2dbc.connection.init.ResourceDatabasePopulator;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.TestPropertySource;
import reactor.core.publisher.Mono;
import reactor.netty.DisposableServer;
import reactor.netty.http.server.HttpServer;

import java.net.URI;
import java.time.Duration;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.CopyOnWriteArrayList;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.*;

@SpringBootTest(properties = {"app.document-jobs.dispatch.enabled=false", "app.file-parsing.dispatch.enabled=false"})
@ActiveProfiles({"local", "test"})
@TestPropertySource(locations = "classpath:application-test.properties", properties = {
        "spring.sql.init.mode=never", "spring.r2dbc.pool.enabled=false", "app.dev-seed.enabled=false",
        "app.file-embedding.dispatch.enabled=false"
})
@DisplayName("파일 파싱 접수 및 종료 결과 복구")
class FileParsingResultReconcilerTest {
    private static final Duration WAIT = Duration.ofSeconds(10);
    private static final String SCHEMA = "parse_lookup_" + UUID.randomUUID().toString().replace("-", "");
    private static final String MISSING = "{\"error\":{\"code\":\"JOB_NOT_FOUND\"}}";
    @Autowired DatabaseClient db;
    @Autowired ConnectionFactory factory;
    @Autowired ObjectMapper mapper;
    @MockitoSpyBean DocumentJobService realResults;
    @DynamicPropertySource
    static void isolateAllConnections(DynamicPropertyRegistry registry) {
        registry.add("spring.r2dbc.properties.schema", () -> SCHEMA);
    }


    private final DocumentJobService results = mock(DocumentJobService.class);
    private final List<String> requests = new CopyOnWriteArrayList<>();
    private final List<String> postBodies = new CopyOnWriteArrayList<>();
    private DisposableServer ai;
    private boolean schemaCreated;
    private String storageKey;
    private long ownerId;
    private long projectId;
    private long fileId;
    private UUID jobId;

    @BeforeEach
    void seedOverdueJobInIsolatedSchema() {
        assertThat(db.sql("SELECT current_database()").mapValue(String.class).one().block(WAIT)).isEqualTo("ptssam_test");
        db.sql("CREATE SCHEMA " + SCHEMA).then().block(WAIT);
        schemaCreated = true;
        assertThat(db.sql("SELECT array_to_string(current_schemas(false), ',')").mapValue(String.class).one().block(WAIT))
                .isEqualTo(SCHEMA);
        new ResourceDatabasePopulator(new ClassPathResource("schema.sql")).populate(factory).block(WAIT);

        ownerId = db.sql("INSERT INTO users (email, password, name) VALUES ('test@example.invalid','test','Owner') RETURNING id")
                .mapValue(Long.class).one().block(WAIT);
        projectId = db.sql("INSERT INTO projects (user_id, title) VALUES (:owner, 'Docs') RETURNING id")
                .bind("owner", ownerId).mapValue(Long.class).one().block(WAIT);
        ProjectFileFixtures.insertPdf(db, projectId, "RFP", "other.pdf", "UPLOADED");
        storageKey = ProjectFileFixtures.insertPdf(db, projectId, "ADDITIONAL", "source.pdf", "UPLOADED");
        fileId = db.sql("SELECT id FROM project_files WHERE storage_key = :key")
                .bind("key", storageKey).mapValue(Long.class).one().block(WAIT);
        jobId = db.sql("""
                INSERT INTO project_file_parsing_jobs (file_id, status, updated_at, next_dispatch_at)
                VALUES (:file, 'PROCESSING', now() - interval '3 minutes', now()) RETURNING job_id
                """).bind("file", fileId).mapValue(UUID.class).one().block(WAIT);
    }

    @AfterEach
    void cleanUp() {
        if (ai != null) ai.disposeNow(WAIT);
        if (schemaCreated) db.sql("DROP SCHEMA " + SCHEMA + " CASCADE").then().block(WAIT);
    }

    @ParameterizedTest
    @ValueSource(strings = {"SUCCEEDED", "FAILED"})
    @DisplayName("식별자가 일치하는 종료 응답을 조회 선점 정보와 함께 전달한다")
    void forwardsMatchingTerminalResultWithItsErrorCode(String status) {
        String code = status.equals("FAILED") ? "DOCUMENT_PARSE_TIMEOUT" : null;
        var expected = new DocumentJobResult(DocumentJobStatus.valueOf(status), code);
        when(results.applyFileResult(any(DocumentJobClaim.class), eq(expected))).thenReturn(Mono.empty());

        startAi(jobId, projectId, fileId, status, code).recover().block(WAIT);

        assertOneLookup();
        verify(results).applyFileResult(any(DocumentJobClaim.class), eq(expected));
        verifyNoMoreInteractions(results);
    }

    @ParameterizedTest
    @ValueSource(strings = {"job", "project", "file"})
    @DisplayName("작업·프로젝트·파일 중 하나라도 다르면 결과를 무시한다")
    void ignoresTerminalResponseWhenOneIdentityDiffers(String field) {
        var reconciler = startAi(field.equals("job") ? UUID.randomUUID() : jobId,
                field.equals("project") ? projectId + 1 : projectId,
                field.equals("file") ? fileId + 1 : fileId, "SUCCEEDED", null);

        reconciler.recover().block(WAIT);

        assertOneLookup();
        verifyNoInteractions(results);
    }

    @ParameterizedTest
    @ValueSource(strings = {"QUEUED", "RUNNING"})
    @DisplayName("처리 중 작업의 대기·실행 응답은 결과 서비스 호출 없이 다음 조회를 예약한다")
    void defersNextLookupWhileAiIsStillProcessing(String status) {
        var reconciler = startAi(jobId, projectId, fileId, status, null);
        reconciler.recover().block(WAIT);
        reconciler.recover().block(WAIT);

        assertOneLookup();
        verifyNoInteractions(results);
        assertThat(db.sql("""
                SELECT status = 'PROCESSING' AND next_dispatch_at > now()
                FROM project_file_parsing_jobs WHERE job_id = :job
                """).bind("job", jobId).mapValue(Boolean.class).one().block(WAIT)).isTrue();
    }

    @ParameterizedTest
    @ValueSource(strings = {"project_files", "projects", "users"})
    @DisplayName("파일·프로젝트·소유자가 삭제되면 조회를 생략한다")
    void skipsLookupAfterSoftDeletion(String table) {
        long id = switch (table) {
            case "project_files" -> fileId;
            case "projects" -> projectId;
            case "users" -> ownerId;
            default -> throw new IllegalArgumentException(table);
        };
        assertThat(db.sql("UPDATE " + table + " SET deleted_at = now() WHERE id = :id")
                .bind("id", id).fetch().rowsUpdated().block(WAIT)).isEqualTo(1L);

        startAi(jobId, projectId, fileId, "SUCCEEDED", null).recover().block(WAIT);

        assertThat(requests).isEmpty();
        verifyNoInteractions(results);
    }

    @Test
    void preservesPermanentInputCodeFromLookupAndMatchingCallback() {
        String code = "EXPECTED_QA_FORMAT_INVALID";
        overdue("PROCESSING");
        worker(200, resultBody(jobId, projectId, fileId, "FAILED", code), realResults, Mono.empty()).recover().block(WAIT);
        realResults.applyFileResult(jobId, new DocumentJobResult(DocumentJobStatus.FAILED, code)).block(WAIT);
        assertParsing("FAILED", code);
        assertThat(embeddingCount()).isZero();
    }

    @Test
    @DisplayName("전송 한도를 소진한 대기 작업의 성공 조회가 파싱을 완료하고 같은 콜백 재전송에도 임베딩 한 건만 남긴다")
    void depletedPendingSuccessCreatesOneEmbedding() {
        overdue("PENDING");
        var reconciler = worker(200, resultBody(jobId, projectId, fileId, "SUCCEEDED", null), realResults, Mono.empty());
        reconciler.recover().block(WAIT);
        assertParsing("SUCCEEDED", null);
        var embeddings = db.sql("SELECT job_id FROM project_file_embedding_jobs WHERE file_id=:file AND status='PENDING'")
                .bind("file", fileId).mapValue(UUID.class).one();
        UUID embeddingId = embeddings.block(WAIT);
        assertThat(embeddingId).isNotNull();
        realResults.applyFileResult(jobId, new DocumentJobResult(DocumentJobStatus.SUCCEEDED, null)).block(WAIT);
        reconciler.recover().block(WAIT);
        assertOneLookup();
        assertThat(embeddings.block(WAIT)).isEqualTo(embeddingId);
        assertThat(embeddingCount()).isOne();
    }

    @Test
    @DisplayName("대기 작업의 명시적 미접수 응답은 같은 복구 주기에서 원본 파일로 다시 전송하고 202를 반영한다")
    void repostsDepletedPendingInSameRecovery() {
        overdue("PENDING");
        worker(404, MISSING, results, Mono.empty()).recover().block(WAIT);
        assertThat(requests).containsExactly(lookupRequest(), "POST /internal/file-parsing-jobs Bearer lookup-test");
        assertThat(postBodies).singleElement().satisfies(body ->
                assertThat(mapper.readTree(body)).isEqualTo(mapper.valueToTree(Map.of(
                        "jobId", jobId.toString(), "projectId", Long.toString(projectId), "fileId", Long.toString(fileId),
                        "fileType", "ADDITIONAL", "storageKey", storageKey))));
        assertParsing("PROCESSING", null);
        assertThat(embeddingCount()).isZero();
        verifyNoInteractions(results);
    }

    @Test
    @DisplayName("이미 접수된 작업의 명시적 미존재 응답은 재전송 없이 AI_JOB_LOST로 종료한다")
    void failsLostProcessingJob() {
        overdue("PROCESSING");
        worker(404, MISSING, realResults, Mono.empty()).recover().block(WAIT);
        assertOneLookup();
        var lost = new DocumentJobResult(DocumentJobStatus.FAILED, "AI_JOB_LOST");
        verify(realResults).applyFileResult(any(DocumentJobClaim.class), eq(lost));
        assertParsing("FAILED", "AI_JOB_LOST");
        assertThat(embeddingCount()).isZero();
    }

    @ParameterizedTest(name = "{0} 작업에 대한 HTTP {1}")
    @CsvSource({"PENDING,404", "PROCESSING,404", "PENDING,503", "PROCESSING,503"})
    @DisplayName("일반 404와 일시 장애는 종료·재전송 없이 다음 조회로 넘긴다")
    void leavesUncertainLookupAlone(String state, int httpStatus) {
        overdue(state);
        var reconciler = worker(httpStatus, httpStatus == 503 ? MISSING : "{\"error\":{\"code\":\"NOT_FOUND\"}}",
                results, Mono.empty());
        reconciler.recover().block(WAIT);
        reconciler.recover().block(WAIT);
        assertOneLookup();
        assertParsing(state, null);
        assertThat(embeddingCount()).isZero();
        verifyNoInteractions(results);
    }

    @ParameterizedTest
    @ValueSource(strings = {"RUNNING", "QUEUED"})
    @DisplayName("전송 한도를 소진한 대기 작업의 대기·실행 응답은 POST 없이 접수를 확정한다")
    void acceptsPendingOnMatchingRunningLookup(String status) {
        overdue("PENDING");
        startAi(jobId, projectId, fileId, status, null).recover().block(WAIT);
        assertOneLookup();
        assertParsing("PROCESSING", null);
        verifyNoInteractions(results);
    }

    @ParameterizedTest(name = "HTTP {0}")
    @ValueSource(ints = {200, 404})
    @DisplayName("조회 중 선점 기한이 변경되면 늦은 성공·작업 유실 응답은 상태와 임베딩을 바꾸지 않는다")
    void discardsTerminalResultFromSupersededLookup(int httpStatus) {
        overdue("PROCESSING");
        // GET 수신 뒤 응답 전에 기한만 바꿔 같은 작업·같은 전송 번호의 오래된 조회를 재현한다.
        var supersede = db.sql("""
                UPDATE project_file_parsing_jobs SET next_dispatch_at=next_dispatch_at+interval '1 day' WHERE job_id=:id
                """).bind("id", jobId).fetch().rowsUpdated().doOnNext(n -> assertThat(n).isOne()).then();
        var expected = httpStatus == 200 ? new DocumentJobResult(DocumentJobStatus.SUCCEEDED, null)
                : new DocumentJobResult(DocumentJobStatus.FAILED, "AI_JOB_LOST");
        worker(httpStatus, httpStatus == 200 ? resultBody(jobId, projectId, fileId, "SUCCEEDED", null) : MISSING,
                realResults, supersede).recover().block(WAIT);
        assertOneLookup();
        verify(realResults).applyFileResult(any(DocumentJobClaim.class), eq(expected));
        assertParsing("PROCESSING", null);
        assertThat(embeddingCount()).isZero();
    }

    @Test
    @DisplayName("AI가 미접수 확인 후 재전송을 422로 거절하면 파싱은 실패하고 임베딩은 등록되지 않는다")
    void rejectsMissingJobOnInvalidRepost() {
        overdue("PENDING");
        var reconciler = worker(404, MISSING, realResults, Mono.empty(), 422, Mono.empty());
        reconciler.recover().block(WAIT);
        reconciler.recover().block(WAIT);

        assertThat(requests).containsExactly(lookupRequest(), "POST /internal/file-parsing-jobs Bearer lookup-test");
        assertParsing("FAILED", "AI_DISPATCH_REJECTED");
        assertThat(embeddingCount()).isZero();
    }

    @Test
    @DisplayName("재전송한 POST의 422 도착 전에 성공 콜백이 커밋되면 파싱 성공과 임베딩 한 건을 보존한다")
    void lateRejectionPreservesSuccessfulCallback() {
        overdue("PENDING");
        var callback = realResults.applyFileResult(jobId, new DocumentJobResult(DocumentJobStatus.SUCCEEDED, null));
        worker(404, MISSING, realResults, Mono.empty(), 422, callback).recover().block(WAIT);

        assertThat(requests).containsExactly(lookupRequest(), "POST /internal/file-parsing-jobs Bearer lookup-test");
        assertParsing("SUCCEEDED", null);
        assertThat(embeddingCount()).isOne();
    }

    private void overdue(String status) {
        db.sql("""
                UPDATE project_file_parsing_jobs SET status=:status, dispatch_attempts=4,
                    updated_at=now()-interval '10 minutes', next_dispatch_at=now()-interval '5 minutes' WHERE job_id=:id
                """).bind("status", status).bind("id", jobId).then().block(WAIT);
    }

    private void assertParsing(String status, String errorCode) {
        var row = db.sql("SELECT status,error_code,dispatch_attempts FROM project_file_parsing_jobs WHERE job_id=:id")
                .bind("id", jobId).fetch().one().block(WAIT);
        assertThat(row).containsEntry("status", status).containsEntry("dispatch_attempts", 4);
        assertThat(row.get("error_code")).isEqualTo(errorCode);
    }

    private long embeddingCount() {
        return db.sql("SELECT count(*) FROM project_file_embedding_jobs").mapValue(Long.class).one().block(WAIT);
    }

    private FileParsingResultReconciler startAi(UUID job, long project, long file, String status, String code) {
        return worker(200, resultBody(job, project, file, status, code), results, Mono.empty());
    }

    private String resultBody(UUID job, long project, long file, String status, String code) {
        return """
                {"jobId":"%s","projectId":"%d","fileId":"%d","status":"%s","errorCode":%s}
                """.formatted(job, project, file, status, code == null ? "null" : "\"" + code + "\"");
    }

    private FileParsingResultReconciler worker(int httpStatus, String body, DocumentJobService service, Mono<Void> beforeReply) {
        return worker(httpStatus, body, service, beforeReply, 202, Mono.empty());
    }

    private FileParsingResultReconciler worker(int httpStatus, String body, DocumentJobService service,
                                               Mono<Void> beforeReply, int postStatus, Mono<Void> beforePostReply) {
        ai = HttpServer.create().host("127.0.0.1").port(0).handle((req, res) -> {
            requests.add(req.method().name() + " " + req.uri() + " " + req.requestHeaders().get("Authorization"));
            if ("POST".equals(req.method().name())) {
                return req.receive().aggregate().asString().doOnNext(postBodies::add)
                        .then(beforePostReply).then(Mono.defer(() -> res.status(postStatus).send().then()));
            }
            return beforeReply.then(Mono.defer(() -> res.status(httpStatus).header("Content-Type", "application/json")
                    .sendString(Mono.just(body)).then()));
        }).bindNow(WAIT);
        URI url = URI.create("ws://127.0.0.1:" + ai.port() + "/ws");
        var jobs = new FileParsingJobRepository(db);
        return new FileParsingResultReconciler(jobs, service, new FileParsingDispatcher(jobs, url, "lookup-test"),
                url, "lookup-test");
    }

    private String lookupRequest() {
        return "GET /internal/file-parsing-jobs/" + jobId + " Bearer lookup-test";
    }

    private void assertOneLookup() {
        assertThat(requests).containsExactly(lookupRequest());
    }
}
