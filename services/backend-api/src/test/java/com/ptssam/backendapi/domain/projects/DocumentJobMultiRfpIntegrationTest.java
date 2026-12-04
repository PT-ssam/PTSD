package com.ptssam.backendapi.domain.projects;

import com.ptssam.backendapi.support.TestHttp;
import com.ptssam.backendapi.domain.projects.service.DocumentJobDispatcher;
import com.ptssam.backendapi.domain.projects.service.DocumentJobService;
import com.ptssam.backendapi.global.security.JwtService;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Named;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.MethodSource;
import org.junit.jupiter.params.provider.Arguments;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.TestPropertySource;
import org.springframework.test.web.reactive.server.WebTestClient;
import reactor.core.publisher.Mono;
import reactor.netty.DisposableServer;
import reactor.netty.http.server.HttpServer;
import tools.jackson.databind.ObjectMapper;

import java.net.URI;
import java.time.Duration;
import java.time.OffsetDateTime;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.stream.Stream;

import static org.assertj.core.api.Assertions.assertThat;

@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT, properties = {
        "app.document-jobs.dispatch.enabled=false",
        "app.document-jobs.callback-token=multi-rfp-callback-test-only"})
@ActiveProfiles({"local", "test"})
@TestPropertySource("classpath:application-test.properties")
@DisplayName("[내부통신] 문서 분석 · 복수 RFP·추가자료 전송·결과 반영")
class DocumentJobMultiRfpIntegrationTest {
    private static final Duration TIMEOUT = Duration.ofSeconds(10);
    private static final String DISPATCH_TOKEN = "multi-rfp-dispatch-test-only";
    @Autowired DatabaseClient database;
    @Autowired DocumentJobService jobs;
    @Autowired ObjectMapper mapper;
    @Autowired JwtService jwt;
    @LocalServerPort int port;
    private WebTestClient client;
    private DisposableServer ai;
    private long owner;
    private long project;
    private final List<String> requests = new CopyOnWriteArrayList<>();

    @BeforeEach
    void setUp() {
        client = TestHttp.client(port, TIMEOUT);
        owner = database.sql("INSERT INTO users (email, password, name) VALUES (:email, 'unused', 'Owner') RETURNING id")
                .bind("email", UUID.randomUUID() + "@example.invalid").mapValue(Long.class).one().block(TIMEOUT);
        project = database.sql("INSERT INTO projects (user_id, title, status) VALUES (:owner, 'Docs', 'UPLOADING') RETURNING id")
                .bind("owner", owner).mapValue(Long.class).one().block(TIMEOUT);
    }

    @AfterEach
    void cleanUp() {
        if (ai != null) ai.disposeNow(TIMEOUT);
        database.sql("DELETE FROM project_document_jobs WHERE project_id = :id").bind("id", project).then()
                .then(database.sql("DELETE FROM project_file_parsing_jobs WHERE file_id IN (SELECT id FROM project_files WHERE project_id = :id)")
                        .bind("id", project).then())
                .then(database.sql("DELETE FROM project_persona_specialties WHERE project_id = :id").bind("id", project).then())
                .then(database.sql("DELETE FROM project_files WHERE project_id = :id").bind("id", project).then())
                .then(database.sql("DELETE FROM projects WHERE id = :id").bind("id", project).then())
                .then(database.sql("DELETE FROM users WHERE id = :id").bind("id", owner).then()).block(TIMEOUT);
    }

    @ParameterizedTest(name = "{index}. {0}")
    @MethodSource("com.ptssam.backendapi.domain.projects.DocumentJobMultiRfpIntegrationTest#optionalFileCases")
    @DisplayName("등록 완료 목록을 그대로 재전송하고 성공 통지를 받으면 READY로 바꾼다")
    void completesDispatchesRetriesAndAcceptsCallback(boolean includeQa, int additionalCount) {
        var expected = new ArrayList<Map<String, String>>();
        expected.add(storeFile("RFP", "first.pdf"));
        expected.add(storeFile("RFP", "second.pdf"));
        expected.add(storeFile("PROPOSAL", "proposal.pdf"));
        expected.add(storeFile("PROPOSAL", "second-proposal.pdf"));
        if (includeQa) expected.add(storeFile("EXPECTED_QA", "qa.pdf"));
        for (int index = 0; index < additionalCount; index++) {
            expected.add(storeFile("ADDITIONAL", "extra-" + index + ".pdf"));
        }

        var csrf = client.get().uri("/api/user/csrf").exchange().expectStatus().isOk().expectBody().returnResult();
        client.post().uri("/api/project/{id}/complete", project)
                .headers(headers -> headers.setBearerAuth(jwt.createAccessToken(owner, 0)))
                .cookie("XSRF-TOKEN", csrf.getResponseCookies().getFirst("XSRF-TOKEN").getValue())
                .header("X-XSRF-TOKEN", mapper.readTree(csrf.getResponseBody()).path("data").path("token").asString())
                .exchange().expectStatus().isOk().expectBody().jsonPath("$.data.status").isEqualTo("PROCESSING");
        UUID job = database.sql("SELECT job_id FROM project_document_jobs WHERE project_id = :id")
                .bind("id", project).mapValue(UUID.class).one().block(TIMEOUT);

        // 이전 버전에서 이미 등록한 작업은 기존 AI 경로와 스냅샷으로 재시도한다.
        database.sql("UPDATE project_document_jobs SET files = CAST(:files AS jsonb) WHERE job_id = :job")
                .bind("files", mapper.writeValueAsString(expected)).bind("job", job).then().block(TIMEOUT);
        var snapshot = database.sql("SELECT files::text FROM project_document_jobs WHERE job_id = :job")
                .bind("job", job).mapValue(String.class).one().block(TIMEOUT);
        assertThat(mapper.readTree(snapshot)).isEqualTo(mapper.valueToTree(expected));

        // 첫 요청은 AI가 받았지만 202 응답을 보내지 않는다. 다음 시도는 같은 작업을 접수한다.
        ai = HttpServer.create().host("127.0.0.1").port(0).handle((request, response) -> {
            if (!request.uri().equals("/internal/document-jobs") || !request.method().name().equals("POST")
                    || !("Bearer " + DISPATCH_TOKEN).equals(request.requestHeaders().get("Authorization"))) {
                return response.status(400).send();
            }
            return request.receive().aggregate().asString().flatMap(body -> {
                requests.add(body);
                return requests.size() == 1 ? Mono.<Void>never() : response.status(202).send().then();
            });
        }).bindNow(TIMEOUT);
        var dispatcher = new DocumentJobDispatcher(jobs, mapper,
                URI.create("ws://127.0.0.1:" + ai.port() + "/internal/ws/sessions"),
                new DocumentJobDispatcher.DispatchProperties(DISPATCH_TOKEN, Duration.ofMinutes(2), true, Duration.ofMinutes(1)));
        dispatcher.dispatchDueJobs().block(TIMEOUT);
        assertState("PENDING", "PROCESSING");
        assertThat(requests).hasSize(1);
        // 15초 선점 기한이 아닌, 첫 실패의 2초 재시도 예약으로 갱신됐는지 DB 시간으로 검사한다.
        var retry = retryState(job);
        assertThat(retry.attempts()).isEqualTo(1);
        assertThat(Duration.between(retry.checkedAt(), retry.nextDispatchAt()).toMillis())
                .isBetween(1L, 2_000L);
        dispatcher.dispatchDueJobs().block(TIMEOUT);
        assertThat(requests).hasSize(1);
        assertThat(retryState(job).attempts()).isEqualTo(1);
        var sent = mapper.readTree(requests.getFirst());
        assertThat(sent.path("jobId").asString()).isEqualTo(job.toString());
        assertThat(sent.path("projectId").asString()).isEqualTo(Long.toString(project));
        assertThat(sent.path("files")).isEqualTo(mapper.valueToTree(expected));

        database.sql("UPDATE project_document_jobs SET next_dispatch_at = CURRENT_TIMESTAMP WHERE job_id = :job")
                .bind("job", job).then().block(TIMEOUT);
        dispatcher.dispatchDueJobs().block(TIMEOUT);
        assertThat(requests).hasSize(2);
        assertThat(requests.get(1)).isEqualTo(requests.getFirst());
        assertState("DISPATCHED", "PROCESSING");
        assertThat(retryState(job).attempts()).isEqualTo(2);

        // 워커와 같은 내부 HTTP 계약으로 결과를 통지한다. 동일 결과 재통지도 성공해야 한다.
        for (int i = 0; i < 2; i++) {
            client.post().uri("/api/internal/document-jobs/{job}/result", job)
                    .headers(headers -> headers.setBearerAuth("multi-rfp-callback-test-only"))
                    .bodyValue(Map.of("status", "SUCCEEDED")).exchange().expectStatus().isNoContent();
        }
        assertState("SUCCEEDED", "READY");
        assertThat(database.sql("SELECT files::text FROM project_document_jobs WHERE job_id = :job")
                .bind("job", job).mapValue(String.class).one().block(TIMEOUT)).isEqualTo(snapshot);
    }

    @ParameterizedTest(name = "버전 경로 포함 여부 = {0}")
    @ValueSource(booleans = {false, true})
    @DisplayName("최초 위원 초안 접수 응답 유실 뒤 임베딩 상태와 선택지가 바뀌어도 같은 작업 ID와 본문을 재전송한다")
    void retriesFrozenDraftAfterLostResponse(boolean versionedStorage) {
        var rfp = storeFile("RFP", "rfp.pdf");
        storeFile("PROPOSAL", "proposal.pdf");
        storeFile("PROPOSAL", "second-proposal.pdf");
        String rfpFileId = database.sql("SELECT id::text AS id FROM project_files WHERE storage_key=:key")
                .bind("key", rfp.get("storageKey")).mapValue(String.class).one().block(TIMEOUT);
        String versionedRoot = "dev/2026.11.25/projects/%d/files/%s/11111111-1111-4111-8111-111111111111"
                .formatted(project, rfpFileId);
        if (versionedStorage) {
            database.sql("UPDATE project_files SET storage_key=:key WHERE storage_key=:original")
                    .bind("key", versionedRoot + "/source.pdf").bind("original", rfp.get("storageKey"))
                    .then().block(TIMEOUT);
        }
        var csrf = client.get().uri("/api/user/csrf").exchange().expectStatus().isOk().expectBody().returnResult();
        client.post().uri("/api/project/{id}/complete", project)
                .headers(headers -> headers.setBearerAuth(jwt.createAccessToken(owner, 0)))
                .cookie("XSRF-TOKEN", csrf.getResponseCookies().getFirst("XSRF-TOKEN").getValue())
                .header("X-XSRF-TOKEN", mapper.readTree(csrf.getResponseBody()).path("data").path("token").asString())
                .exchange().expectStatus().isOk();
        database.sql("""
                WITH parsed AS (
                    INSERT INTO project_file_parsing_jobs(file_id, status)
                    SELECT id, 'SUCCEEDED' FROM project_files WHERE project_id = :id RETURNING file_id
                )
                INSERT INTO project_file_embedding_jobs(file_id, status)
                SELECT file_id, 'SUCCEEDED' FROM parsed
                """).bind("id", project).then().block(TIMEOUT);
        var expectedFiles = database.sql("""
                SELECT f.id::text, f.file_type::text, e.job_id::text
                FROM project_files f JOIN project_file_embedding_jobs e ON e.file_id = f.id
                WHERE f.project_id = :id ORDER BY f.file_type, f.id
                """).bind("id", project).map((row, meta) -> {
                    String id = row.get("id", String.class);
                    Map<String, String> expected = new HashMap<>(Map.of(
                            "fileId", id, "fileType", row.get("file_type", String.class),
                            "embeddingJobId", row.get("job_id", String.class)));
                    if (versionedStorage && id.equals(rfpFileId)) {
                        expected.put("docJsonKey", versionedRoot + "/file-jobs/v1/parsed/doc.json");
                    }
                    return expected;
                }).all().collectList().block(TIMEOUT);
        database.sql("""
                INSERT INTO project_persona_specialties(project_id, persona_field_id, name)
                SELECT :id, persona_field_id, '보안 심사' FROM persona_fields WHERE code = 'SECURITY'
                """).bind("id", project).then().block(TIMEOUT);
        var expectedSpecialties = database.sql("""
                SELECT project_persona_specialty_id::text AS id, name, persona_field_id::text AS "fieldId"
                FROM project_persona_specialties WHERE project_id = :id AND is_active
                ORDER BY project_persona_specialty_id
                """).bind("id", project).fetch().all().collectList().block(TIMEOUT);
        assertThat(expectedSpecialties).hasSize(20);
        UUID job = database.sql("SELECT job_id FROM project_document_jobs WHERE project_id = :id")
                .bind("id", project).mapValue(UUID.class).one().block(TIMEOUT);
        ai = HttpServer.create().host("127.0.0.1").port(0).handle((request, response) -> {
            if (!request.uri().equals("/internal/initial-persona-draft-jobs") ||
                    !request.method().name().equals("POST") ||
                    !("Bearer " + DISPATCH_TOKEN).equals(request.requestHeaders().get("Authorization"))) {
                return response.status(400).send();
            }
            return request.receive().aggregate().asString().flatMap(body -> {
                requests.add(body);
                // 첫 요청은 기록하되 응답을 전달하지 않는다.
                return requests.size() == 1 ? Mono.<Void>never() : response.status(202).send().then();
            });
        }).bindNow(TIMEOUT);
        var uri = URI.create("ws://127.0.0.1:" + ai.port());
        var properties = new DocumentJobDispatcher.DispatchProperties(DISPATCH_TOKEN, Duration.ofMinutes(2),
                false, Duration.ofMinutes(1));
        new DocumentJobDispatcher(jobs, mapper, uri, properties).dispatchDueJobs().block(TIMEOUT);
        assertState("PENDING", "PROCESSING");
        assertThat(requests).hasSize(1);
        String storedBody = database.sql("SELECT initial_draft_request::text FROM project_document_jobs WHERE job_id = :id")
                .bind("id", job).mapValue(String.class).one().block(TIMEOUT);
        assertThat(requests).containsExactly(storedBody);
        var body = mapper.readTree(storedBody);
        assertThat(body.path("jobId").asString()).isEqualTo(job.toString());
        assertThat(body.path("projectId").asString()).isEqualTo(Long.toString(project));
        if (versionedStorage) {
            OffsetDateTime createdAt = database.sql("SELECT created_at FROM project_document_jobs WHERE job_id=:job")
                    .bind("job", job).mapValue(OffsetDateTime.class).one().block(TIMEOUT);
            assertThat(java.time.Instant.parse(body.path("submittedAt").asString())).isEqualTo(createdAt.toInstant());
        } else {
            assertThat(body.has("submittedAt")).isFalse();
        }
        assertThat(expectedFiles).hasSize(3);
        assertThat(body.path("files")).isEqualTo(mapper.valueToTree(expectedFiles));
        assertThat(body.path("options").path("requiredFields").size()).isEqualTo(5);
        assertThat(body.path("options").path("specialties")).isEqualTo(mapper.valueToTree(expectedSpecialties));

        // 최초 전송 뒤 준비 조건이 깨져도 같은 작업은 저장된 본문으로 재선점한다.
        assertThat(database.sql("""
                UPDATE project_file_embedding_jobs SET status = 'FAILED', error_code = 'TEST_FAILURE'
                WHERE file_id IN (SELECT id FROM project_files WHERE project_id = :id AND file_type = 'RFP')
                """).bind("id", project).fetch().rowsUpdated().block(TIMEOUT)).isEqualTo(1L);
        assertThat(database.sql("""
                UPDATE project_persona_specialties SET is_active = false WHERE project_id = :id
                """).bind("id", project).fetch().rowsUpdated().block(TIMEOUT)).isEqualTo(expectedSpecialties.size());
        database.sql("UPDATE project_document_jobs SET next_dispatch_at = CURRENT_TIMESTAMP WHERE job_id = :id")
                .bind("id", job).then().block(TIMEOUT);
        new DocumentJobDispatcher(jobs, mapper, uri, properties).dispatchDueJobs().block(TIMEOUT);
        assertThat(requests).containsExactly(storedBody, storedBody);
        assertState("DISPATCHED", "PROCESSING");
        assertThat(retryState(job).attempts()).isEqualTo(2);
    }

    private Map<String, String> storeFile(String type, String name) {
        String key = ProjectFileFixtures.insertPdf(database, project, type, name, "UPLOADED");
        return Map.of("fileType", type, "storageKey", key);
    }

    private RetryState retryState(UUID job) {
        return database.sql("""
                SELECT dispatch_attempts, next_dispatch_at, CURRENT_TIMESTAMP AS checked_at
                FROM project_document_jobs WHERE job_id = :job
                """).bind("job", job).map((row, metadata) -> new RetryState(
                        row.get("dispatch_attempts", Integer.class),
                        row.get("next_dispatch_at", OffsetDateTime.class),
                        row.get("checked_at", OffsetDateTime.class))).one().block(TIMEOUT);
    }

    private record RetryState(int attempts, OffsetDateTime nextDispatchAt, OffsetDateTime checkedAt) {}

    private void assertState(String jobStatus, String projectStatus) {
        assertThat(database.sql("""
                SELECT j.status || '/' || p.status::text FROM project_document_jobs j
                JOIN projects p ON p.id = j.project_id WHERE p.id = :id
                """).bind("id", project).mapValue(String.class).one().block(TIMEOUT))
                .isEqualTo(jobStatus + "/" + projectStatus);
    }

    static Stream<Arguments> optionalFileCases() {
        return Stream.of(false, true).flatMap(includeQa -> Stream.of(0, 1, 2)
                .map(count -> Arguments.of(Named.of("예상 Q&A " + (includeQa ? "포함" : "미포함")
                        + "·추가자료 " + count + "개", includeQa), count)));
    }
}
