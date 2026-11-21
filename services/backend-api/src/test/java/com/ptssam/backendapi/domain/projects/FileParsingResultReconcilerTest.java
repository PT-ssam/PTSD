package com.ptssam.backendapi.domain.projects;

import com.ptssam.backendapi.domain.projects.dto.DocumentJobResult;
import com.ptssam.backendapi.domain.projects.entity.DocumentJobStatus;
import com.ptssam.backendapi.domain.projects.repository.FileParsingJobRepository;
import com.ptssam.backendapi.domain.projects.service.DocumentJobService;
import com.ptssam.backendapi.domain.projects.service.FileParsingResultReconciler;
import io.r2dbc.spi.ConnectionFactories;
import io.r2dbc.spi.ConnectionFactoryOptions;
import io.r2dbc.spi.Option;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.core.env.Environment;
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
import java.util.UUID;
import java.util.concurrent.CopyOnWriteArrayList;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.*;

@SpringBootTest(properties = {"app.document-jobs.dispatch.enabled=false", "app.file-parsing.dispatch.enabled=false"})
@ActiveProfiles({"local", "test"})
@TestPropertySource(locations = "classpath:application-test.properties", properties = {
        "spring.sql.init.mode=never", "app.dev-seed.enabled=false"
})
class FileParsingResultReconcilerTest {
    private static final Duration WAIT = Duration.ofSeconds(10);
    @Autowired DatabaseClient admin;
    @Autowired Environment environment;

    private final DocumentJobService results = mock(DocumentJobService.class);
    private final List<String> requests = new CopyOnWriteArrayList<>();
    private DatabaseClient db;
    private DisposableServer ai;
    private String schema;
    private long ownerId;
    private long projectId;
    private long fileId;
    private UUID jobId;

    @BeforeEach
    void seedOverdueJobInIsolatedSchema() {
        var options = ConnectionFactoryOptions.parse(environment.getRequiredProperty("spring.r2dbc.url"));
        assertThat(options.getValue(ConnectionFactoryOptions.DATABASE)).isEqualTo("ptssam_test");
        String name = "parse_lookup_" + UUID.randomUUID().toString().replace("-", "");
        admin.sql("CREATE SCHEMA " + name).then().block(WAIT);
        schema = name;
        var factory = ConnectionFactories.get(options.mutate()
                .option(ConnectionFactoryOptions.USER, environment.getRequiredProperty("spring.r2dbc.username"))
                .option(ConnectionFactoryOptions.PASSWORD, environment.getRequiredProperty("spring.r2dbc.password"))
                .option(Option.valueOf("schema"), schema).build());
        db = DatabaseClient.create(factory);
        new ResourceDatabasePopulator(new ClassPathResource("schema.sql")).populate(factory).block(WAIT);

        ownerId = db.sql("INSERT INTO users (email, password, name) VALUES ('test@example.invalid','test','Owner') RETURNING id")
                .mapValue(Long.class).one().block(WAIT);
        projectId = db.sql("INSERT INTO projects (user_id, title) VALUES (:owner, 'Docs') RETURNING id")
                .bind("owner", ownerId).mapValue(Long.class).one().block(WAIT);
        String key = ProjectFileFixtures.insertPdf(db, projectId, "RFP", "source.pdf", "UPLOADED");
        fileId = db.sql("SELECT id FROM project_files WHERE storage_key = :key")
                .bind("key", key).mapValue(Long.class).one().block(WAIT);
        jobId = db.sql("""
                INSERT INTO project_file_parsing_jobs (file_id, status, updated_at, next_dispatch_at)
                VALUES (:file, 'PROCESSING', now() - interval '3 minutes', now()) RETURNING job_id
                """).bind("file", fileId).mapValue(UUID.class).one().block(WAIT);
    }

    @AfterEach
    void cleanUp() {
        if (ai != null) ai.disposeNow(WAIT);
        if (schema != null) admin.sql("DROP SCHEMA " + schema + " CASCADE").then().block(WAIT);
    }

    @ParameterizedTest
    @ValueSource(strings = {"SUCCEEDED", "FAILED"})
    void forwardsMatchingTerminalResultWithItsErrorCode(String status) {
        String code = status.equals("FAILED") ? "DOCUMENT_PARSE_TIMEOUT" : null;
        var expected = new DocumentJobResult(DocumentJobStatus.valueOf(status), code);
        when(results.applyFileResult(jobId, expected)).thenReturn(Mono.empty());

        startAi(jobId, projectId, fileId, status, code).recover().block(WAIT);

        assertOneLookup();
        verify(results).applyFileResult(jobId, expected);
        verifyNoMoreInteractions(results);
    }

    @ParameterizedTest
    @ValueSource(strings = {"job", "project", "file"})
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

    private FileParsingResultReconciler startAi(UUID job, long project, long file, String status, String code) {
        String body = """
                {"jobId":"%s","projectId":"%d","fileId":"%d","status":"%s","errorCode":%s}
                """.formatted(job, project, file, status, code == null ? "null" : "\"" + code + "\"");
        ai = HttpServer.create().host("127.0.0.1").port(0).handle((req, res) -> {
            requests.add(req.method().name() + " " + req.uri() + " " + req.requestHeaders().get("Authorization"));
            return res.header("Content-Type", "application/json").sendString(Mono.just(body));
        }).bindNow(WAIT);
        return new FileParsingResultReconciler(new FileParsingJobRepository(db), results,
                URI.create("ws://127.0.0.1:" + ai.port() + "/ws"), "lookup-test");
    }

    private void assertOneLookup() {
        assertThat(requests).containsExactly("GET /internal/file-parsing-jobs/" + jobId + " Bearer lookup-test");
    }
}
