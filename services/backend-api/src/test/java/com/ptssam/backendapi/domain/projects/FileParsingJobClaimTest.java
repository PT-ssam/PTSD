package com.ptssam.backendapi.domain.projects;

import com.ptssam.backendapi.domain.projects.dto.FileParsingDispatch;
import com.ptssam.backendapi.domain.projects.repository.FileParsingJobRepository;
import io.r2dbc.spi.ConnectionFactories;
import io.r2dbc.spi.ConnectionFactoryOptions;
import io.r2dbc.spi.Option;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.core.env.Environment;
import org.springframework.core.io.ClassPathResource;
import org.springframework.r2dbc.connection.R2dbcTransactionManager;
import org.springframework.r2dbc.connection.init.ResourceDatabasePopulator;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.TestPropertySource;
import org.springframework.transaction.ReactiveTransactionManager;
import org.springframework.transaction.reactive.TransactionalOperator;
import com.ptssam.backendapi.domain.projects.service.FileParsingDispatcher;
import reactor.core.publisher.Mono;
import reactor.core.publisher.Sinks;
import reactor.core.scheduler.Schedulers;
import reactor.netty.http.server.HttpServer;
import tools.jackson.databind.ObjectMapper;
import tools.jackson.databind.JsonNode;
import java.net.URI;
import java.util.List;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.CountDownLatch;

import java.time.Duration;
import java.util.UUID;
import java.util.concurrent.TimeUnit;

import static org.assertj.core.api.Assertions.assertThat;

@SpringBootTest(properties = {
        "app.document-jobs.dispatch.enabled=false", "app.file-parsing.dispatch.enabled=false"
})
@ActiveProfiles({"local", "test"})
@TestPropertySource(locations = "classpath:application-test.properties", properties = {
        "spring.sql.init.mode=never", "app.dev-seed.enabled=false"
})
@DisplayName("[내부통신] 파일 파싱 · 전송 작업 선점")
class FileParsingJobClaimTest {
    private static final Duration WAIT = Duration.ofSeconds(10);
    private static final Duration LEASE = Duration.ofMinutes(1);

    @Autowired DatabaseClient admin;
    @Autowired Environment environment;
    @Autowired ObjectMapper mapper;
    private DatabaseClient db;
    private FileParsingJobRepository jobs;
    private ReactiveTransactionManager transactions;
    private String schema;

    @BeforeEach
    void createIsolatedQueue() {
        var options = ConnectionFactoryOptions.parse(environment.getRequiredProperty("spring.r2dbc.url"));
        assertThat(options.getValue(ConnectionFactoryOptions.DATABASE)).isEqualTo("ptssam_test");
        String name = "file_claim_" + UUID.randomUUID().toString().replace("-", "");
        admin.sql("CREATE SCHEMA " + name).then().block(WAIT);
        schema = name;
        // 두 연결 모두 같은 임시 스키마만 조회한다. 다른 실행의 작업은 선점할 수 없다.
        var factory = ConnectionFactories.get(options.mutate()
                .option(ConnectionFactoryOptions.USER, environment.getRequiredProperty("spring.r2dbc.username"))
                .option(ConnectionFactoryOptions.PASSWORD, environment.getRequiredProperty("spring.r2dbc.password"))
                .option(Option.valueOf("schema"), schema).build());
        db = DatabaseClient.create(factory);
        new ResourceDatabasePopulator(new ClassPathResource("schema.sql")).populate(factory).block(WAIT);
        jobs = new FileParsingJobRepository(db);
        transactions = new R2dbcTransactionManager(factory);
    }

    @AfterEach
    void removeIsolatedQueue() {
        if (schema != null) {
            admin.sql("DROP SCHEMA " + schema + " CASCADE").then().block(WAIT);
        }
    }

    @Test
    @DisplayName("제출 전 파일도 선점하고 잠긴 작업을 건너뛴 뒤 만료 작업만 같은 ID로 재선점한다")
    void claimsIndependentFilesAndFencesExpiredAttempt() throws Exception {
        var keys = seedFiles();
        // 첫 파드의 DB 트랜잭션을 열어 둔 동안 두 번째 연결에서 다른 작업을 선점한다.
        var locked = Sinks.<FileParsingDispatch>one();
        var release = Sinks.<Void>empty();
        var firstTransaction = TransactionalOperator.create(transactions).transactional(
                jobs.claimDue(1, 2, LEASE).single().flatMap(file -> {
                    locked.tryEmitValue(file);
                    return release.asMono();
                })).toFuture();
        FileParsingDispatch first;
        try {
            first = locked.asMono().block(WAIT);
            var second = jobs.claimDue(1, 2, LEASE).single().block(WAIT);
            assertThat(first.claim().jobId()).isNotEqualTo(second.claim().jobId());
            assertThat(first.fileId()).isNotEqualTo(second.fileId());
            assertThat(java.util.List.of(first.storageKey(), second.storageKey()))
                    .containsExactlyInAnyOrderElementsOf(keys);
        } finally {
            release.tryEmitEmpty();
            firstTransaction.get(WAIT.toMillis(), TimeUnit.MILLISECONDS);
        }
        db.sql("UPDATE project_file_parsing_jobs SET next_dispatch_at = CURRENT_TIMESTAMP WHERE job_id = :id")
                .bind("id", first.claim().jobId()).then().block(WAIT);
        var retry = jobs.claimDue(1, 2, LEASE).single().block(WAIT);
        assertThat(retry.claim().jobId()).isEqualTo(first.claim().jobId());
        assertThat(retry.claim().attempt()).isEqualTo(2);
        assertThat(jobs.scheduleRetry(first.claim(), Duration.ZERO).block(WAIT)).isZero();
        assertThat(jobs.scheduleRetry(retry.claim(), Duration.ZERO).block(WAIT)).isEqualTo(1);
        assertThat(jobs.claimDue(1, 2, LEASE).collectList().block(WAIT)).isEmpty();
    }

    @Test
    @DisplayName("프로젝트 제출 전 두 요청을 모두 받은 뒤에만 응답해도 두 파일 모두 접수된다")
    void dispatchesBothFilesBeforeEitherResponse() {
        seedFiles();
        var received = new CountDownLatch(2);
        var bothReceived = Sinks.<Void>empty();
        var server = HttpServer.create().host("127.0.0.1").port(0).handle((req, res) ->
                req.receive().aggregate().then(Mono.defer(() -> {
                    received.countDown();
                    if (received.getCount() == 0) {
                        bothReceived.tryEmitEmpty();
                    }
                    return bothReceived.asMono().then(res.status(202).send().then());
                }))).bindNow(WAIT);
        try {
            var dispatcher = new FileParsingDispatcher(jobs,
                    URI.create("ws://127.0.0.1:" + server.port() + "/ws"), "file-test");
            dispatcher.runDueJobs().block(WAIT);
            assertThat(db.sql("SELECT status FROM project_file_parsing_jobs").mapValue(String.class)
                    .all().collectList().block(WAIT)).containsExactly("PROCESSING", "PROCESSING");
        } finally {
            bothReceived.tryEmitEmpty();
            server.disposeNow(WAIT);
        }
    }

    @Test
    @DisplayName("한 파일의 응답 유실 → 다른 파일은 정상 접수하고 유실된 요청만 같은 작업 ID로 재전송")
    void retriesLostResponseWithSameJobId() {
        var keys = seedFiles();
        var requests = new CopyOnWriteArrayList<JsonNode>();
        var server = HttpServer.create().host("127.0.0.1").port(0).handle((req, res) -> {
            if (!"POST".equals(req.method().name()) || !"/internal/file-parsing-jobs".equals(req.uri())
                    || !"Bearer file-test".equals(req.requestHeaders().get("Authorization"))) {
                return res.status(403).send();
            }
            // 병렬 첫 요청의 Jackson 캐시 초기화는 모의 서버 이벤트 루프 밖에서 수행한다.
            return req.receive().aggregate().asString().publishOn(Schedulers.boundedElastic()).flatMap(body -> {
                var payload = mapper.readTree(body);
                requests.add(payload);
                if (keys.getFirst().equals(payload.path("storageKey").asString())
                        && requests.stream().filter(payload::equals).count() == 1) {
                    return Mono.<Void>never();
                }
                return res.status(202).send().then();
            });
        }).bindNow(WAIT);
        try {
            var dispatcher = new FileParsingDispatcher(jobs,
                    URI.create("ws://127.0.0.1:" + server.port() + "/ws"), "file-test");
            dispatcher.runDueJobs().block(WAIT);
            var lost = requests.stream().filter(r -> keys.getFirst().equals(r.path("storageKey").asString()))
                    .findFirst().orElseThrow();
            var job = UUID.fromString(lost.path("jobId").asString());
            assertThat(db.sql("SELECT status FROM project_file_parsing_jobs WHERE job_id <> :job")
                    .bind("job", job).mapValue(String.class).one().block(WAIT)).isEqualTo("PROCESSING");
            assertThat(db.sql("""
                    UPDATE project_file_parsing_jobs SET next_dispatch_at = CURRENT_TIMESTAMP
                    WHERE job_id = :job AND status = 'PENDING' AND dispatch_attempts = 1
                    """).bind("job", job).fetch().rowsUpdated().block(WAIT)).isEqualTo(1);
            dispatcher.runDueJobs().block(WAIT);
            assertThat(requests).hasSize(3);
            assertThat(requests.getLast()).isEqualTo(lost);
            assertThat(db.sql("SELECT status FROM project_file_parsing_jobs WHERE job_id = :job")
                    .bind("job", job).mapValue(String.class).one().block(WAIT)).isEqualTo("PROCESSING");
        } finally {
            server.disposeNow(WAIT);
        }
    }

    private List<String> seedFiles() {
        long owner = db.sql("""
                INSERT INTO users (email, password, name) VALUES (gen_random_uuid()::text, 'test', '테스트')
                RETURNING id
                """).mapValue(Long.class).one().block(WAIT);
        long project = db.sql("INSERT INTO projects (user_id, title) VALUES (:owner, '선점 테스트') RETURNING id")
                .bind("owner", owner).mapValue(Long.class).one().block(WAIT);
        String keyA = ProjectFileFixtures.insertPdf(db, project, "RFP", "A.pdf", "UPLOADED");
        String keyB = ProjectFileFixtures.insertPdf(db, project, "RFP", "B.pdf", "UPLOADED");
        db.sql("""
                INSERT INTO project_file_parsing_jobs (file_id)
                SELECT id FROM project_files WHERE project_id = :project
                """).bind("project", project).then().block(WAIT);

        return List.of(keyA, keyB);
    }
}
