package com.ptssam.backendapi.domain.projects;

import com.ptssam.backendapi.domain.projects.service.DocumentJobDispatcher;
import com.ptssam.backendapi.domain.projects.service.DocumentJobService;
import com.ptssam.backendapi.global.security.JwtService;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Named;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.MethodSource;
import org.junit.jupiter.params.provider.Arguments;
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
        client = WebTestClient.bindToServer().baseUrl("http://127.0.0.1:" + port)
                .responseTimeout(TIMEOUT).build();
        owner = database.sql("INSERT INTO users (email, password, name) VALUES (:email, 'unused', 'Owner') RETURNING id")
                .bind("email", UUID.randomUUID() + "@example.invalid").mapValue(Long.class).one().block(TIMEOUT);
        project = database.sql("INSERT INTO projects (user_id, title, status) VALUES (:owner, 'Docs', 'UPLOADING') RETURNING id")
                .bind("owner", owner).mapValue(Long.class).one().block(TIMEOUT);
    }

    @AfterEach
    void cleanUp() {
        if (ai != null) ai.disposeNow(TIMEOUT);
        database.sql("DELETE FROM project_document_jobs WHERE project_id = :id").bind("id", project).then()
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

    private Map<String, String> storeFile(String type, String name) {
        String key = "projects/" + project + "/" + type + "/" + name;
        database.sql("""
                INSERT INTO project_files (project_id, file_type, original_name, storage_key, content_type, file_size, status)
                VALUES (:id, CAST(:type AS project_file_type), :name, :key, 'application/pdf', 5, 'UPLOADED')
                """).bind("id", project).bind("type", type).bind("name", name).bind("key", key).then().block(TIMEOUT);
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
