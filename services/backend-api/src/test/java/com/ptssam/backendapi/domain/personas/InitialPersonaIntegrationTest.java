package com.ptssam.backendapi.domain.personas;

import com.ptssam.backendapi.domain.personas.dto.PersonaDraft;
import com.ptssam.backendapi.domain.personas.dto.GeneratedQuestion;
import com.ptssam.backendapi.domain.personas.service.PersonaService;
import com.ptssam.backendapi.domain.personas.service.PersonaResultService;
import com.ptssam.backendapi.domain.personas.service.PersonaDispatcher;
import com.ptssam.backendapi.domain.personas.repository.PersonaDispatchRepository;
import com.ptssam.backendapi.domain.personas.dto.PersonaGenerationResult;
import com.ptssam.backendapi.domain.personas.dto.PersonaGenerationResult.Member;
import com.ptssam.backendapi.domain.projects.service.DocumentJobDispatcher;
import com.ptssam.backendapi.domain.projects.service.DocumentJobService;
import com.ptssam.backendapi.domain.projects.service.ProjectService;
import com.ptssam.backendapi.domain.sessions.service.SessionService;
import com.ptssam.backendapi.global.security.JwtService;
import com.ptssam.backendapi.support.TestHttp;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import io.r2dbc.spi.ConnectionFactory;
import io.r2dbc.spi.Result;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.system.CapturedOutput;
import org.springframework.boot.test.system.OutputCaptureExtension;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.http.MediaType;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.TestPropertySource;
import org.springframework.test.web.reactive.server.WebTestClient;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Mono;
import reactor.core.publisher.Sinks;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.ObjectMapper;
import tools.jackson.databind.node.ObjectNode;

import java.math.BigDecimal;
import java.time.Duration;
import java.net.URI;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;
import java.util.function.BiConsumer;
import java.util.function.Consumer;
import reactor.netty.http.server.HttpServer;
import reactor.core.scheduler.Schedulers;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.stream.Collectors;
import java.util.stream.IntStream;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT, properties = {
        "aws.s3.enabled=false",
        "app.document-jobs.callback-token=test-persona-worker",
        "app.document-jobs.lock-timeout-ms=2000"
})
@ActiveProfiles({"local", "test"})
@TestPropertySource("classpath:application-test.properties")
@DisplayName("최초 페르소나 구성 등록·공개 조회")
class InitialPersonaIntegrationTest {
    private static final Duration TIMEOUT = Duration.ofSeconds(10);
    private static final int PERSONA_CODEC_LIMIT_BYTES = 2 * 1024 * 1024;
    private static final String PATH = "/api/project/{projectId}/personas/initial";
    private static final String OPTIONS = "/api/persona-options";
    private static final String PROJECT_DETAIL = "/api/project/{projectId}";
    private static final String INTERNAL_INITIAL = "/api/internal/project/{projectId}/personas/initial";

    private static List<GeneratedQuestion> questions(String... texts) {
        return Arrays.stream(texts).map(GeneratedQuestion::fromLegacyText).toList();
    }

    @LocalServerPort int port;
    @Autowired DatabaseClient db;
    @Autowired DocumentJobService jobs;
    @Autowired ConnectionFactory connections;
    @Autowired PersonaService service;
    @Autowired ProjectService projects;
    @Autowired SessionService sessionService;
    @Autowired PersonaDispatchRepository dispatchJobs;
    @Autowired PersonaResultService personaResults;
    @Autowired JwtService jwt;
    @Autowired ObjectMapper mapper;
    @Value("${spring.http.codecs.max-in-memory-size}") String responseBufferSize;

    private WebTestClient client;
    private long owner, project, position, gender, affinity, specialty;
    private List<Map<String, Object>> fields;
    private List<PersonaDraft> drafts;
    private final String code = UUID.randomUUID().toString();

    @BeforeEach
    void fixture() {
        // 이 클래스는 DB를 공유한다. 이전 테스트의 작업이 새 테스트의 선점 한도를 차지하지 않게 한다.
        db.sql("""
                UPDATE persona_generation_jobs
                SET next_dispatch_at='infinity',
                    dispatch_rejection_retry_at=CASE WHEN dispatch_rejection_retry_at IS NOT NULL
                                                    THEN 'infinity'::timestamptz END
                WHERE status IN ('PENDING', 'DISPATCHED')
                """).then().block(TIMEOUT);
        client = TestHttp.client(port, TIMEOUT);
        owner = createUser();
        project = createProject(owner);
        position = lookup("persona_positions", "persona_position_id", "직책");
        gender = lookup("persona_genders", "persona_gender_id", "성별");
        affinity = lookup("persona_affinities", "persona_affinity_id", "우호도");
        fields = db.sql("""
                SELECT persona_field_id, code, name FROM persona_fields
                WHERE required_for_initial ORDER BY persona_field_id
                """).fetch().all().collectList().block(TIMEOUT);
        assertThat(fields).hasSize(5);
        specialty = specialty(project, field(0));
        drafts = new ArrayList<>();
        for (int i = 0; i < fields.size(); i++) {
            drafts.add(new PersonaDraft("위원" + i, position, field(i), i == 0 ? specialty : null, gender, affinity));
        }
    }

    @Test
    @DisplayName("로그인한 사용자는 프로젝트별 세부분야를 제외한 활성 공통 선택지와 아바타를 조회한다")
    void listsPersonaOptions() {
        lookup("persona_fields", "persona_field_id", "선택 분야"); // required_for_initial 기본값은 false
        var tables = Map.of("fields", "field", "positions", "position", "genders", "gender", "affinities", "affinity");
        for (String group : tables.keySet()) {
            db.sql("INSERT INTO persona_" + group + "(code,name,is_active) VALUES (:code,'비활성',false)")
                    .bind("code", "inactive-" + code).then().block(TIMEOUT);
        }
        var body = client.get().uri(OPTIONS).headers(h -> h.setBearerAuth(jwt.createAccessToken(owner, 0)))
                .exchange().expectStatus().isOk().expectBody().returnResult().getResponseBody();
        var data = mapper.readTree(body).path("data");
        assertThat(data.propertyNames()).containsExactlyInAnyOrder("fields", "positions", "genders", "affinities", "avatars");
        tables.forEach((group, singular) -> {
            var expected = db.sql("SELECT persona_" + singular + "_id::text AS id, code, name FROM persona_" + group
                            + " WHERE is_active").fetch().all().map(row -> (JsonNode) mapper.valueToTree(row))
                    .collectList().block(TIMEOUT);
            assertThat(data.path(group).isArray()).as(group).isTrue();
            assertThat(data.path(group).values()).as(group).containsExactlyInAnyOrderElementsOf(expected);
        });

        var avatars = data.path("avatars");
        assertThat(avatars.isArray()).isTrue();
        var expectedAvatars = db.sql("""
                SELECT avatar_id AS "avatarId", gender_code AS "genderCode",
                       age_group AS "ageGroup", voice_pack_id AS "voicePackId" FROM persona_avatars
                """).fetch().all().map(row -> (JsonNode) mapper.valueToTree(row)).collectList().block(TIMEOUT);
        assertThat(expectedAvatars).hasSize(16);
        var first = avatars.valueStream().filter(a -> "m1".equals(a.path("avatarId").asString()))
                .findFirst().orElseThrow();
        assertThat(first.propertyNames()).containsExactlyInAnyOrder("avatarId", "genderCode", "ageGroup", "voicePackId");
        assertThat(first.path("genderCode").asString()).isEqualTo("MALE");
        assertThat(first.path("ageGroup").asString()).isEqualTo("중년");
        assertThat(first.path("voicePackId").isNull()).isTrue();
        assertThat(avatars.values()).containsExactlyInAnyOrderElementsOf(expectedAvatars);
    }

    @Test
    @DisplayName("공통 선택지가 같으면 304, 아바타 음성팩이 바뀌면 새 ETag와 200을 반환한다")
    void revalidatesPersonaOptions() {
        String token = jwt.createAccessToken(owner, 0);
        var first = client.get().uri(OPTIONS).headers(headers -> headers.setBearerAuth(token))
                .exchange().expectStatus().isOk()
                .expectHeader().value("Cache-Control", value -> assertThat(value).contains("no-cache", "private"))
                .expectBody().returnResult();
        String etag = first.getResponseHeaders().getETag();
        assertThat(etag).matches("W/\"[0-9a-f]{64}\"");

        client.get().uri(OPTIONS).headers(headers -> headers.setBearerAuth(token))
                .header("If-None-Match", etag).exchange().expectStatus().isNotModified()
                .expectHeader().valueEquals("ETag", etag)
                .expectHeader().value("Cache-Control", value -> assertThat(value).contains("no-cache", "private"))
                .expectBody().isEmpty();

        db.sql("UPDATE persona_avatars SET voice_pack_id='test-voice-pack' WHERE avatar_id='m1'").then().block(TIMEOUT);
        try {
            var updated = client.get().uri(OPTIONS).headers(headers -> headers.setBearerAuth(token))
                    .header("If-None-Match", etag).exchange().expectStatus().isOk().expectBody().returnResult();
            assertThat(updated.getResponseHeaders().getETag()).isNotNull().isNotEqualTo(etag);
            var avatar = mapper.readTree(updated.getResponseBody()).path("data").path("avatars").valueStream()
                    .filter(value -> "m1".equals(value.path("avatarId").asString())).findFirst().orElseThrow();
            assertThat(avatar.path("voicePackId").asString()).isEqualTo("test-voice-pack");
        } finally {
            db.sql("UPDATE persona_avatars SET voice_pack_id=NULL WHERE avatar_id='m1'").then().block(TIMEOUT);
        }
    }

    @Test
    @DisplayName("공통 선택지 미인증 조회는 401이고 로그인해도 이전 아바타 경로는 404다")
    void requiresLoginAndRemovesAvatarCatalogRoute() {
        client.get().uri(OPTIONS).exchange().expectStatus().isUnauthorized();
        client.get().uri("/api/persona-avatars").headers(h -> h.setBearerAuth(jwt.createAccessToken(owner, 0)))
                .exchange().expectStatus().isNotFound();
    }

    @Test
    @DisplayName("서비스 등록과 재전송은 동일한 구성 ID를 반환하고 프로젝트 상세는 소유자에게만 상태를 제공한다")
    void registersInitialSetThroughInternalApi() {
        assertThat(generationDetail().isNull()).isTrue();
        var registered = postInitial("test-persona-worker", drafts).expectStatus().isOk()
                .expectBody().returnResult().getResponseBody();
        long set = db.sql("SELECT persona_set_id FROM persona_sets WHERE project_id=:p")
                .bind("p", project).mapValue(Long.class).one().block(TIMEOUT);
        assertStringId(mapper.readTree(registered).path("data").path("personaSetId"), set);
        var replay = postInitial("test-persona-worker", drafts).expectStatus().isOk()
                .expectBody().returnResult().getResponseBody();
        assertStringId(mapper.readTree(replay).path("data").path("personaSetId"), set);

        var changed = new ArrayList<>(drafts);
        changed.set(1, new PersonaDraft("다른 위원", position, field(1), null, gender, affinity));
        postInitial("test-persona-worker", changed).expectStatus().isEqualTo(409);
        assertCounts(5, 1, 5, 1);
        assertGeneration(set, "PENDING", null);
        String otherToken = jwt.createAccessToken(createUser(), 0);
        client.get().uri(PROJECT_DETAIL, project).headers(h -> h.setBearerAuth(otherToken))
                .exchange().expectStatus().isNotFound();
        client.get().uri(PROJECT_DETAIL, project).exchange().expectStatus().isUnauthorized();
    }

    @Test
    @DisplayName("서비스 토큰 누락·오류 및 소유자 JWT로는 최초 구성을 등록할 수 없다")
    void requiresServiceTokenForRegistration() {
        postInitial(null, drafts).expectStatus().isUnauthorized();
        postInitial("wrong-service-token", drafts).expectStatus().isUnauthorized();
        postInitial(jwt.createAccessToken(owner, 0), drafts).expectStatus().isUnauthorized();
        assertCounts(0, 0, 0, 0);
    }

    @ParameterizedTest
    @ValueSource(strings = {"DISPATCHED", "PENDING"})
    @DisplayName("구버전 AI 콜백 거절 또는 POST 응답 유실 후 GET으로 최초 초안을 등록한다")
    void reconcilesInitialDraftWithoutCallback(String status) {
        UUID job = seedInitialDraftJob(status);
        if (status.equals("DISPATCHED")) {
            postInitial("test-persona-worker", drafts).expectStatus().isEqualTo(409);
            assertCounts(0, 0, 0, 0);
        }
        withDraftLookup(job, dispatcher -> dispatcher.reconcileDueJobs().block(TIMEOUT));
        assertInitialDraftCompleted(job);
        if (status.equals("DISPATCHED")) {
            long set = db.sql("SELECT persona_set_id FROM persona_sets WHERE project_id=:p")
                    .bind("p", project).mapValue(Long.class).one().block(TIMEOUT);
            var people = db.sql("SELECT persona_id FROM personas WHERE project_id=:p ORDER BY persona_id")
                    .bind("p", project).mapValue(Long.class).all()
                    .map(id -> new Member(id, "프롬프트 " + id, questions("질문 " + id)))
                    .collectList().block(TIMEOUT);
            createSession(Map.of("projectId", project)).expectStatus().isEqualTo(409);
            callback(markPersonaJobSent(set), new PersonaGenerationResult(1, "SUCCEEDED", "v1", people, null),
                    "test-persona-worker").expectStatus().isNoContent();
            assertThat(projectDetail().path("status").asString()).isEqualTo("READY");
            createSession(Map.of("projectId", project)).expectStatus().isCreated()
                    .expectBody().jsonPath("$.data.sessionId").isNotEmpty();
        }
    }

    @Test
    @DisplayName("재사용한 프로젝트 ID의 이전 콜백은 거절하고 현재 작업만 한 번 등록한다")
    void rejectsLateDraftAfterProjectIdReuse() {
        UUID previousJob = seedInitialDraftJob("DISPATCHED");
        var stale = new ArrayList<PersonaDraft>();
        for (int i = 0; i < fields.size(); i++) {
            stale.add(new PersonaDraft("초기화 전 위원" + i, position, field(i), null, gender, affinity));
        }
        db.sql("DELETE FROM project_document_jobs WHERE project_id=:p").bind("p", project).then().block(TIMEOUT);
        db.sql("DELETE FROM project_persona_specialties WHERE project_id=:p").bind("p", project).then().block(TIMEOUT);
        db.sql("DELETE FROM projects WHERE id=:p").bind("p", project).then().block(TIMEOUT);
        db.sql("INSERT INTO projects(id,user_id,title,status) VALUES (:p,:u,'초기화 후','PROCESSING')")
                .bind("p", project).bind("u", owner).then().block(TIMEOUT);
        specialty = specialty(project, field(0));
        drafts.set(0, new PersonaDraft("위원0", position, field(0), specialty, gender, affinity));
        UUID currentJob = seedInitialDraftJob("DISPATCHED");

        postInitial("test-persona-worker", stale, previousJob).expectStatus().isEqualTo(409);
        postInitial("test-persona-worker", stale).expectStatus().isEqualTo(409);
        assertCounts(0, 0, 0, 0);
        assertThat(db.sql("SELECT status FROM project_document_jobs WHERE job_id=:job")
                .bind("job", currentJob).mapValue(String.class).one().block(TIMEOUT)).isEqualTo("DISPATCHED");

        postInitial("test-persona-worker", drafts, currentJob).expectStatus().isOk();
        postInitial("test-persona-worker", drafts, currentJob).expectStatus().isOk();
        assertInitialDraftCompleted(currentJob);
    }

    @Test
    @DisplayName("GET 결과와 최초 등록 콜백이 같은 프로젝트 잠금을 기다린 뒤 한 구성으로 수렴한다")
    void reconcilesInitialDraftRacingWithCallback() {
        UUID job = seedInitialDraftJob("DISPATCHED");
        withDraftLookup(job, dispatcher -> {
            var holder = Mono.from(connections.create()).block(TIMEOUT);
            try {
                Mono.from(holder.beginTransaction()).block(TIMEOUT);
                int pid = Mono.from(holder.createStatement(
                                "SELECT pg_backend_pid() AS pid FROM projects WHERE id=$1 FOR UPDATE")
                        .bind(0, project).execute())
                        .flatMap(result -> Mono.from(result.map((row, meta) -> row.get("pid", Integer.class))))
                        .block(TIMEOUT);
                var callback = Mono.fromRunnable(() -> postInitial("test-persona-worker", drafts, job)
                                .expectStatus().isOk()).subscribeOn(Schedulers.boundedElastic());
                var both = Mono.when(dispatcher.reconcileDueJobs(), callback).toFuture();
                try {
                    // 두 번째 트랜잭션은 첫 대기자의 행 잠금 뒤에 줄을 설 수도 있다.
                    db.sql("""
                            WITH RECURSIVE waiting(pid) AS (
                                SELECT CAST(:holder AS integer)
                                UNION
                                SELECT a.pid FROM pg_stat_activity a JOIN waiting w
                                  ON w.pid = ANY(pg_blocking_pids(a.pid))
                            )
                            SELECT count(*) >= 3 FROM waiting
                            """).bind("holder", pid).mapValue(Boolean.class).one()
                            .filter(Boolean::booleanValue)
                            .repeatWhenEmpty(repeats -> repeats.delayElements(Duration.ofMillis(10)))
                            .block(TIMEOUT);
                } finally {
                    Mono.from(holder.rollbackTransaction()).block(TIMEOUT);
                }
                Mono.fromFuture(both).block(TIMEOUT);
            } finally {
                Mono.from(holder.close()).block(TIMEOUT);
            }
        });
        assertInitialDraftCompleted(job);
    }

    @ParameterizedTest(name = "{0}")
    @ValueSource(strings = {"PENDING", "DISPATCHED"})
    @DisplayName("초안 조회에서 경로 404는 대기하고 작업 미존재는 실패로 확정한다")
    void failsMissingInitialDraft(String status) {
        UUID job = seedInitialDraftJob(status);
        String path = "/internal/initial-persona-draft-jobs/" + job;
        withMissingJobLookup(path, uri -> new DocumentJobDispatcher(jobs, mapper, uri,
                        new DocumentJobDispatcher.DispatchProperties(
                                "persona-test", Duration.ofMinutes(2), true, Duration.ofMinutes(1)))
                .reconcileDueJobs().block(TIMEOUT), () -> {
            assertProjectStatus("PROCESSING");
            assertThat(db.sql("SELECT status FROM project_document_jobs WHERE job_id=:job")
                    .bind("job", job).mapValue(String.class).one().block(TIMEOUT)).isEqualTo(status);
            db.sql("UPDATE project_document_jobs SET next_dispatch_at=now(), next_reconcile_at=now() WHERE job_id=:job")
                    .bind("job", job).then().block(TIMEOUT);
        });
        assertThat(db.sql("SELECT status, error_code FROM project_document_jobs WHERE job_id=:job")
                .bind("job", job).fetch().one().block(TIMEOUT))
                .containsEntry("status", "FAILED").containsEntry("error_code", "AI_JOB_LOST");
        assertProjectStatus("FAILED");
        assertCounts(0, 0, 0, 0);
    }

    @ParameterizedTest(name = "{0}")
    @ValueSource(strings = {"PENDING", "DISPATCHED"})
    @DisplayName("질문 조회에서 경로 404는 대기하고 현재 시도의 작업 미존재는 실패로 확정한다")
    void failsMissingPersonaJob(String status) {
        long set = registerInitialSet();
        UUID job = markPersonaJobSent(set);
        db.sql("""
                UPDATE persona_generation_jobs
                SET status=CAST(:status AS persona_generation_job_status),
                    attempt_no=2, dispatch_attempts=:dispatches, next_dispatch_at=now()
                WHERE persona_generation_job_id=:job
                """).bind("status", status).bind("job", job).bind("dispatches", status.equals("PENDING") ? 4 : 1)
                .then().block(TIMEOUT);
        String path = "/internal/persona-generation-jobs/" + job + "?attemptNo=2";
        withMissingJobLookup(path, uri -> personaDispatcher(uri.getPort()).runDueJobs().block(TIMEOUT), () -> {
            assertProjectStatus("PROCESSING");
            assertThat(jobStatus(set)).isEqualTo(status);
            forceLookup(set);
        });
        assertGeneration(set, "FAILED", "AI_JOB_LOST");
        assertProjectStatus("FAILED");
    }

    @ParameterizedTest(name = "{0}")
    @ValueSource(strings = {"콜백", "상태 조회"})
    @DisplayName("마지막 초안 요청이 늦게 접수돼도 다섯 번째 전송 없이 최초 구성을 등록한다")
    void recoversLateInitialDraft(String recovery) {
        UUID job = seedInitialDraftJob("PENDING");
        db.sql("UPDATE project_document_jobs SET dispatch_attempts=3 WHERE job_id=:job")
                .bind("job", job).then().block(TIMEOUT);
        byte[] success = mapper.writeValueAsBytes(Map.of("status", "SUCCEEDED", "projectId", Long.toString(project),
                "jobId", job, "personas", drafts));
        String path = "/internal/initial-persona-draft-jobs";
        withLateAcceptance(path, path + "/" + job, job, success, (port, accept) -> {
            var dispatcher = new DocumentJobDispatcher(jobs, mapper, URI.create("ws://127.0.0.1:" + port),
                    new DocumentJobDispatcher.DispatchProperties("persona-test", Duration.ofMinutes(2), true, Duration.ofMinutes(1)));
            dispatcher.dispatchDueJobs().block(TIMEOUT);
            forceDraftLookup(job);
            dispatcher.runDueJobs().block(TIMEOUT);
            assertProjectStatus("FAILED");
            assertThat(draftState(job)).containsEntry("status", "FAILED")
                    .containsEntry("error_code", "AI_JOB_LOST").containsEntry("dispatch_attempts", 4);

            accept.run();
            if (recovery.equals("콜백")) {
                postInitial("test-persona-worker", drafts, job).expectStatus().isOk();
            } else {
                forceDraftLookup(job);
                dispatcher.runDueJobs().block(TIMEOUT);
            }
            assertInitialDraftCompleted(job);
            postInitial("test-persona-worker", drafts, job).expectStatus().isOk();
            assertCounts(5, 1, 5, 1);
            assertThat(draftState(job)).containsEntry("error_code", null).containsEntry("dispatch_attempts", 4);
        });
    }

    @ParameterizedTest(name = "{0}")
    @ValueSource(strings = {"콜백", "상태 조회"})
    @DisplayName("마지막 질문 요청이 늦게 접수돼도 다섯 번째 전송 없이 질문을 한 번만 저장한다")
    void recoversLatePersonaJob(String recovery) {
        long set = registerInitialSet();
        db.sql("INSERT INTO project_document_jobs(project_id,status,files) VALUES (:p,'SUCCEEDED','[]')")
                .bind("p", project).then().block(TIMEOUT);
        UUID job = db.sql("""
                UPDATE persona_generation_jobs SET attempt_no=2, dispatch_attempts=3, next_dispatch_at=now()
                WHERE persona_set_id=:set RETURNING persona_generation_job_id
                """).bind("set", set).mapValue(UUID.class).one().block(TIMEOUT);
        var people = db.sql("SELECT persona_id FROM persona_set_members WHERE persona_set_id=:set")
                .bind("set", set).mapValue(Long.class).all()
                .map(id -> new Member(id, "프롬프트 " + id, questions("늦게 받은 질문 " + id))).collectList().block(TIMEOUT);
        var success = new PersonaGenerationResult(2, "SUCCEEDED", "v1", people, null);
        String path = "/internal/persona-generation-jobs";
        withLateAcceptance(path, path + "/" + job + "?attemptNo=2", job, personaLookupPayload(job, success),
                (port, accept) -> {
                    var dispatcher = personaDispatcher(port);
                    dispatcher.runDueJobs().block(TIMEOUT);
                    forceLookup(set);
                    dispatcher.runDueJobs().block(TIMEOUT);
                    assertProjectStatus("FAILED");
                    assertGeneration(set, "FAILED", "AI_JOB_LOST");

                    accept.run();
                    if (recovery.equals("콜백")) {
                        callback(job, success, "test-persona-worker").expectStatus().isNoContent();
                    } else {
                        forceLookup(set);
                        dispatcher.runDueJobs().block(TIMEOUT);
                    }
                    assertProjectStatus("READY");
                    assertGeneration(set, "SUCCEEDED", null);
                    callback(job, success, "test-persona-worker").expectStatus().isNoContent();
                    assertThat(db.sql("""
                            SELECT type FROM user_notifications WHERE user_id=:u AND project_id=:p ORDER BY notification_id
                            """).bind("u", owner).bind("p", project).mapValue(String.class).all().collectList().block(TIMEOUT))
                            .containsExactly("PROJECT_ANALYSIS_FAILED", "PROJECT_ANALYSIS_DONE");
                    assertThat(db.sql("""
                            SELECT attempt_no, dispatch_attempts FROM persona_generation_jobs WHERE persona_set_id=:set
                            """).bind("set", set).fetch().one().block(TIMEOUT))
                            .containsEntry("attempt_no", 2).containsEntry("dispatch_attempts", 4);
                    assertThat(db.sql("""
                            SELECT question_text FROM questions JOIN persona_set_members USING (persona_id)
                            WHERE persona_set_id=:set
                            """).bind("set", set).mapValue(String.class).all().collectList().block(TIMEOUT))
                            .containsExactlyInAnyOrderElementsOf(people.stream()
                                    .map(person -> "늦게 받은 질문 " + person.personaId()).toList());
                });
    }

    private void withLateAcceptance(String postPath, String getPath, UUID job, byte[] success,
                                    BiConsumer<Integer, Runnable> verify) {
        var requests = new CopyOnWriteArrayList<String>();
        var posted = new AtomicReference<String>();
        var completed = new AtomicReference<byte[]>();
        var server = HttpServer.create().host("127.0.0.1").port(0).handle((req, res) -> {
            if ("POST".equals(req.method().name()) && postPath.equals(req.uri())) {
                requests.add("POST");
                return req.receive().aggregate().asString().doOnNext(posted::set).then(Mono.never());
            }
            if ("GET".equals(req.method().name()) && getPath.equals(req.uri())) {
                requests.add("GET");
                byte[] body = completed.get();
                res.header("Content-Type", MediaType.APPLICATION_JSON_VALUE);
                return body == null ? res.status(404).sendString(Mono.just("{\"error\":{\"code\":\"JOB_NOT_FOUND\"}}"))
                        : res.sendByteArray(Mono.just(body));
            }
            return res.status(404).send();
        }).bindNow(TIMEOUT);
        try {
            verify.accept(server.port(), () -> {
                assertThat(requests).containsExactly("POST", "GET");
                assertThat(mapper.readTree(posted.get()).path("jobId").asString()).isEqualTo(job.toString());
                completed.set(success);
            });
            assertThat(requests.stream().filter("POST"::equals)).hasSize(1);
        } finally {
            server.disposeNow(TIMEOUT);
        }
    }

    private void forceDraftLookup(UUID job) {
        db.sql("UPDATE project_document_jobs SET next_dispatch_at=now(), next_reconcile_at=now() WHERE job_id=:job")
                .bind("job", job).then().block(TIMEOUT);
    }

    private Map<String, Object> draftState(UUID job) {
        return db.sql("SELECT status, error_code, dispatch_attempts FROM project_document_jobs WHERE job_id=:job")
                .bind("job", job).fetch().one().block(TIMEOUT);
    }

    private void withMissingJobLookup(String path, Consumer<URI> lookup, Runnable checkAndReschedule) {
        var requests = new CopyOnWriteArrayList<String>();
        var replies = new AtomicInteger();
        var server = HttpServer.create().host("127.0.0.1").port(0).handle((req, res) -> {
            requests.add(req.method().name() + " " + req.uri());
            if (!"GET".equals(req.method().name()) || !path.equals(req.uri())) return res.status(500).send();
            String body = replies.getAndIncrement() == 0 ? "{\"detail\":\"Not Found\"}"
                    : "{\"error\":{\"code\":\"JOB_NOT_FOUND\"}}";
            return res.status(404).header("Content-Type", MediaType.APPLICATION_JSON_VALUE).sendString(Mono.just(body));
        }).bindNow(TIMEOUT);
        try {
            var uri = URI.create("ws://127.0.0.1:" + server.port());
            lookup.accept(uri);
            checkAndReschedule.run();
            lookup.accept(uri);
            assertThat(requests).containsExactly("GET " + path, "GET " + path);
        } finally {
            server.disposeNow(TIMEOUT);
        }
    }

    private UUID seedInitialDraftJob(String status) {
        UUID job = UUID.randomUUID();
        var files = List.of(Map.of("fileId", "1", "fileType", "RFP", "embeddingJobId", UUID.randomUUID()));
        String body = mapper.writeValueAsString(Map.of("jobId", job, "projectId", Long.toString(project),
                "files", files, "options", Map.of()));
        return db.sql("""
                INSERT INTO project_document_jobs(job_id, project_id, status, dispatch_attempts,
                    next_dispatch_at, next_reconcile_at, files, initial_draft_request)
                VALUES (:job, :project, :status, :attempts, now() - interval '1 minute',
                    now() - interval '1 minute', CAST(:files AS jsonb), CAST(:body AS jsonb))
                RETURNING job_id
                """).bind("job", job).bind("project", project).bind("status", status)
                .bind("attempts", status.equals("PENDING") ? 4 : 1)
                .bind("files", mapper.writeValueAsString(files)).bind("body", body)
                .mapValue(UUID.class).one().block(TIMEOUT);
    }

    private void withDraftLookup(UUID job, java.util.function.Consumer<DocumentJobDispatcher> run) {
        var requests = new CopyOnWriteArrayList<String>();
        String path = "/internal/initial-persona-draft-jobs/" + job;
        String body = mapper.writeValueAsString(Map.of("status", "SUCCEEDED", "projectId", Long.toString(project),
                "jobId", job, "personas", drafts));
        var server = HttpServer.create().host("127.0.0.1").port(0).handle((req, res) -> {
            if (req.uri().contains(job.toString())) requests.add(req.method().name() + " " + req.uri());
            if (!"GET".equals(req.method().name()) || !path.equals(req.uri())) return res.status(404).send();
            return res.header("Content-Type", "application/json").sendString(Mono.just(body));
        }).bindNow(TIMEOUT);
        try {
            var uri = URI.create("ws://127.0.0.1:" + server.port());
            var properties = new DocumentJobDispatcher.DispatchProperties("persona-test", Duration.ofMinutes(2),
                    true, Duration.ofMinutes(1));
            run.accept(new DocumentJobDispatcher(jobs, mapper, uri, properties));
            assertThat(requests).containsExactly("GET " + path);
        } finally {
            server.disposeNow(TIMEOUT);
        }
    }

    private void assertInitialDraftCompleted(UUID job) {
        var projectState = db.sql("SELECT status::text AS status, initial_persona_set_id FROM projects WHERE id=:p")
                .bind("p", project).fetch().one().block(TIMEOUT);
        assertThat(projectState).containsEntry("status", "PROCESSING").containsEntry("initial_persona_set_id", null);
        assertThat(db.sql("SELECT status FROM project_document_jobs WHERE job_id=:job")
                .bind("job", job).mapValue(String.class).one().block(TIMEOUT)).isEqualTo("SUCCEEDED");
        assertCounts(5, 1, 5, 1);
        assertThat(db.sql("SELECT name FROM personas WHERE project_id=:p").bind("p", project)
                .mapValue(String.class).all().collectList().block(TIMEOUT))
                .containsExactlyInAnyOrderElementsOf(drafts.stream().map(PersonaDraft::name).toList());
    }

    private WebTestClient.ResponseSpec postInitial(String token, List<PersonaDraft> personas) {
        return postInitial(token, personas, null);
    }

    private WebTestClient.ResponseSpec postInitial(String token, List<PersonaDraft> personas, UUID jobId) {
        var request = client.post().uri(INTERNAL_INITIAL, project);
        if (token != null) request.headers(h -> h.setBearerAuth(token));
        return request.bodyValue(jobId == null ? Map.of("personas", personas)
                : Map.of("personas", personas, "jobId", jobId)).exchange();
    }

    @ParameterizedTest(name = "{0}에 유효한 ID보다 0.9 큰 수를 보내면 전체 등록을 거절한다")
    @ValueSource(strings = {"positionId", "fieldId", "specialtyId", "genderId", "affinityId"})
    void rejectsFractionalDraftId(String idField) {
        JsonNode request = mapper.valueToTree(Map.of("personas", drafts));
        var first = (ObjectNode) request.path("personas").get(0);
        long validId = first.get(idField).asLong();
        first.put(idField, BigDecimal.valueOf(validId).add(new BigDecimal("0.9")));
        postInitialJson(request).expectStatus().isBadRequest();
        assertCounts(0, 0, 0, 0);
    }

    @ParameterizedTest(name = "{index}번째 공백 입력은 400으로 거절한다")
    @ValueSource(strings = {"", "   ", "\t\r\n"})
    @DisplayName("세부분야 ID의 빈 문자열·공백은 등록을 거절하고 데이터를 남기지 않는다")
    void rejectsBlankSpecialtyId(String value) {
        JsonNode request = mapper.valueToTree(Map.of("personas", drafts));
        ((ObjectNode) request.path("personas").get(0)).put("specialtyId", value);
        postInitialJson(request).expectStatus().isBadRequest();
        assertCounts(0, 0, 0, 0);
    }

    @Test
    @DisplayName("페르소나 선택지 ID는 숫자 문자열 양끝에 공백이 있어도 등록한다")
    void acceptsPaddedPositionId() {
        JsonNode request = mapper.valueToTree(Map.of("personas", drafts));
        ((ObjectNode) request.path("personas").get(0)).put("positionId", " " + position + " ");
        postInitialJson(request).expectStatus().isOk();
        assertCounts(5, 1, 5, 1);
    }

    @Test
    @DisplayName("세부분야 ID의 JSON null은 미선택으로 저장한다")
    void acceptsNullSpecialtyId() {
        JsonNode request = mapper.valueToTree(Map.of("personas", drafts));
        ((ObjectNode) request.path("personas").get(0)).putNull("specialtyId");
        postInitialJson(request).expectStatus().isOk();
        assertCounts(5, 1, 5, 1);
        assertThat(db.sql("SELECT project_persona_specialty_id IS NULL FROM personas WHERE project_id=:p AND name=:name")
                .bind("p", project).bind("name", drafts.getFirst().name()).mapValue(Boolean.class).one().block(TIMEOUT))
                .isTrue();
    }

    private WebTestClient.ResponseSpec postInitialJson(JsonNode request) {
        return client.post().uri(INTERNAL_INITIAL, project).headers(h -> h.setBearerAuth("test-persona-worker"))
                .contentType(MediaType.APPLICATION_JSON).bodyValue(mapper.writeValueAsBytes(request)).exchange();
    }

    @ParameterizedTest(name = "{0}인 경우 기존 프로젝트 상세와 생성 충돌을 함께 반환한다")
    @ValueSource(strings = {"후보 복수", "단일 후보의 생성 작업 누락"})
    void reportsCandidateConflictInProjectDetail(String scenario) {
        db.sql("""
                INSERT INTO project_document_jobs(project_id,status,error_code,files)
                VALUES (:p,'FAILED','DOCUMENT_FAILED','[]')
                """).bind("p", project).then().block(TIMEOUT);
        var before = projectDetail();
        assertThat(before.path("initialPersonaGeneration").isNull()).isTrue();
        long set = registerInitialSet();
        if (scenario.equals("후보 복수")) {
            insertOtherCandidate();
        } else {
            db.sql("DELETE FROM persona_generation_jobs WHERE persona_set_id=:s")
                    .bind("s", set).then().block(TIMEOUT);
        }
        var detail = projectDetail();
        for (String field : List.of("projectId", "title", "status", "createdAt", "presentationAt", "jobStatus", "errorCode")) {
            assertThat(before.has(field)).as("기존 상세 필드 %s", field).isTrue();
            assertThat(detail.path(field)).as("충돌 후 상세 필드 %s", field).isEqualTo(before.path(field));
        }
        var generation = detail.path("initialPersonaGeneration");
        assertThat(generation.path("personaSetId").isNull()).isTrue();
        assertThat(generation.path("generationStatus").isNull()).isTrue();
        assertThat(generation.path("errorCode").asString()).isEqualTo("INITIAL_PERSONA_SET_CONFLICT");
    }

    @Test
    @DisplayName("공개 후 과거 실패 구성과 추가 후보가 함께 있어도 공개 포인터의 성공 상태를 반환한다")
    void prefersPublishedSetOverOtherCandidates() {
        long published = registerInitialSet();
        publish(published);
        long historical = insertOtherCandidate();
        db.sql("UPDATE persona_sets SET created_at=created_at-interval '1 day' WHERE persona_set_id=:s")
                .bind("s", historical).then().block(TIMEOUT);
        db.sql("""
                UPDATE persona_generation_jobs SET status='FAILED', error_code='PAST_FAILURE', completed_at=now()
                WHERE persona_set_id=:s
                """).bind("s", historical).then().block(TIMEOUT);
        insertOtherCandidate();
        assertGeneration(published, "SUCCEEDED", null);
    }

    private long insertOtherCandidate() {
        return db.sql("""
                WITH candidate AS (
                    INSERT INTO persona_sets(project_id) VALUES (:p) RETURNING persona_set_id
                )
                INSERT INTO persona_generation_jobs(persona_set_id) SELECT persona_set_id FROM candidate
                RETURNING persona_set_id
                """).bind("p", project).mapValue(Long.class).one().block(TIMEOUT);
    }

    private JsonNode generationDetail() {
        return projectDetail().path("initialPersonaGeneration");
    }

    private JsonNode projectDetail() {
        String token = jwt.createAccessToken(owner, 0);
        var body = client.get().uri(PROJECT_DETAIL, project).headers(h -> h.setBearerAuth(token)).exchange()
                .expectStatus().isOk().expectBody().returnResult().getResponseBody();
        return mapper.readTree(body).path("data");
    }

    private void assertGeneration(long set, String status, String errorCode) {
        var generation = generationDetail();
        assertStringId(generation.path("personaSetId"), set);
        assertThat(generation.path("generationStatus").asString()).isEqualTo(status);
        var error = generation.path("errorCode");
        if (errorCode == null) assertThat(error.isNull()).isTrue();
        else assertThat(error.asString()).isEqualTo(errorCode);
    }

    @ParameterizedTest(name = "{index}. {0}")
    @ValueSource(strings = {"접수 응답 유실 후 재전송", "생성 결과가 접수 응답보다 먼저 도착"})
    @DisplayName("모의 AI에 최초 위원과 문서를 전송하고 접수·콜백 순서에 맞게 상태를 보존한다")
    void dispatchesToAi(String scenario) {
        boolean lost = scenario.startsWith("접수");
        long set = registerInitialSet();
        UUID job = db.sql("SELECT persona_generation_job_id FROM persona_generation_jobs WHERE persona_set_id=:s")
                .bind("s", set).mapValue(UUID.class).one().block(TIMEOUT);
        var received = new CopyOnWriteArrayList<JsonNode>();
        var server = HttpServer.create().host("127.0.0.1").port(0).handle((req, res) -> {
            if (!"POST".equals(req.method().name()) || !"/internal/persona-generation-jobs".equals(req.uri())
                    || !"Bearer persona-test".equals(req.requestHeaders().get("Authorization"))) {
                return res.status(403).send();
            }
            return req.receive().aggregate().asString().publishOn(Schedulers.boundedElastic()).flatMap(body -> {
                var request = mapper.readTree(body);
                received.add(request);
                if (lost && received.size() == 1) return Mono.<Void>never();
                if (!lost) {
                    var people = new ArrayList<Member>();
                    for (var person : request.path("personas")) {
                        people.add(new Member(Long.parseLong(person.path("personaId").asString()), "프롬프트", questions("질문")));
                    }
                    callback(job, new PersonaGenerationResult(1, "SUCCEEDED", "v1", people, null), "test-persona-worker")
                            .expectStatus().isNoContent();
                }
                return res.status(202).send().then();
            });
        }).bindNow(TIMEOUT);
        try {
            var dispatcher = personaDispatcher(server.port());
            dispatcher.runDueJobs().block(TIMEOUT);
            assertThat(received).isEmpty();
            db.sql("""
                    INSERT INTO project_document_jobs(project_id, status, files)
                    VALUES (:p, 'SUCCEEDED', '[{"fileType":"RFP","storageKey":"original/key.pdf"}]'::jsonb)
                    """).bind("p", project).then().block(TIMEOUT);
            Mono.when(dispatcher.runDueJobs(), dispatcher.runDueJobs()).block(TIMEOUT);
            assertThat(received).hasSize(1);
            var payload = received.getFirst();
            assertThat(payload.path("jobId").asString()).isEqualTo(job.toString());
            assertThat(payload.path("attemptNo").asInt()).isOne();
            assertThat(payload.path("projectId").asString()).isEqualTo(String.valueOf(project));
            assertThat(payload.path("personaSetId").asString()).isEqualTo(String.valueOf(set));
            assertThat(payload.path("files").get(0).path("storageKey").asString()).isEqualTo("original/key.pdf");
            assertThat(payload.path("personas").size()).isEqualTo(5);
            var first = payload.path("personas").get(0);
            assertThat(first.path("name").asString()).isEqualTo("위원0");
            assertThat(first.path("specialty").asString()).isEqualTo("세부분야");
            assertThat(first.path("field").asString()).isEqualTo(fields.getFirst().get("code"));
            assertThat(first.path("affinity").asString()).isEqualTo(code);
            if (lost) {
                assertThat(db.sql("SELECT next_dispatch_at BETWEEN now()-interval '2 seconds' AND now()+interval '2 seconds' FROM persona_generation_jobs WHERE persona_set_id=:s")
                        .bind("s", set).mapValue(Boolean.class).one().block(TIMEOUT)).isTrue();
                assertThat(db.sql("""
                        UPDATE persona_generation_jobs SET next_dispatch_at=now()
                        WHERE persona_set_id=:s AND status='PENDING' AND dispatch_attempts=1 AND attempt_no=1
                        """).bind("s", set).fetch().rowsUpdated().block(TIMEOUT)).isEqualTo(1);
                dispatcher.runDueJobs().block(TIMEOUT);
                assertThat(received).containsExactly(payload, payload);
            } else {
                get(project, owner).expectStatus().isOk();
            }
            assertThat(db.sql("SELECT status::text FROM persona_generation_jobs WHERE persona_set_id=:s")
                    .bind("s", set).mapValue(String.class).one().block(TIMEOUT)).isEqualTo(lost ? "DISPATCHED" : "SUCCEEDED");
        } finally {
            server.disposeNow(TIMEOUT);
        }
    }

    @ParameterizedTest(name = "{index}. {0}")
    @ValueSource(strings = {"성공", "실패"})
    @DisplayName("네 번째 접수가 불확실하면 재전송을 멈추고 상태 조회로 결과를 복구한다")
    void recoversByLookup(String outcome) {
        long set = registerInitialSet();
        var job = db.sql("""
                UPDATE persona_generation_jobs SET dispatch_attempts=3 WHERE persona_set_id=:set
                RETURNING persona_generation_job_id
                """).bind("set", set).mapValue(UUID.class).one().block(TIMEOUT);
        db.sql("INSERT INTO project_document_jobs(project_id,status,files) VALUES (:p,'SUCCEEDED','[]')")
                .bind("p", project).then().block(TIMEOUT);
        var posts = new java.util.concurrent.atomic.AtomicInteger();
        var gets = new java.util.concurrent.atomic.AtomicInteger();
        var body = new java.util.concurrent.atomic.AtomicReference<String>();
        var path = "/internal/persona-generation-jobs/" + job + "?attemptNo=1";
        var server = HttpServer.create().host("127.0.0.1").port(0).handle((req, res) -> {
            if (!"Bearer persona-test".equals(req.requestHeaders().get("Authorization"))) return res.status(403).send();
            if ("POST".equals(req.method().name())) {
                return req.receive().aggregate().asString().flatMap(payload -> {
                    if (payload.contains(job.toString())) posts.incrementAndGet();
                    return res.status(503).send().then();
                });
            }
            if (!"GET".equals(req.method().name()) || !path.equals(req.uri())) return res.status(404).send();
            gets.incrementAndGet();
            String response = body.get();
            if (response == null) return res.status(404).send();
            return res.header("Content-Type", "application/json").sendString(Mono.just(response));
        }).bindNow(TIMEOUT);
        try {
            var dispatcher = personaDispatcher(server.port());
            dispatcher.runDueJobs().block(TIMEOUT);
            dispatcher.runDueJobs().block(TIMEOUT);
            assertThat(posts.get()).isOne();
            assertThat(gets.get()).isZero();
            assertThat(db.sql("""
                    SELECT dispatch_attempts=4 AND next_dispatch_at > now()+interval '110 seconds'
                    FROM persona_generation_jobs WHERE persona_set_id=:s
                    """).bind("s", set).mapValue(Boolean.class).one().block(TIMEOUT)).isTrue();

            forceLookup(set);
            Mono.when(dispatcher.runDueJobs(), dispatcher.runDueJobs()).block(TIMEOUT);
            assertThat(gets.get()).isOne();
            assertThat(jobStatus(set)).isEqualTo("PENDING");

            body.set("");
            forceLookup(set);
            dispatcher.runDueJobs().block(TIMEOUT);
            assertThat(jobStatus(set)).isEqualTo("PENDING");
            body.set(mapper.writeValueAsString(Map.of("jobId", job, "attemptNo", 2, "status", "RUNNING")));
            forceLookup(set);
            dispatcher.runDueJobs().block(TIMEOUT);
            assertThat(jobStatus(set)).isEqualTo("PENDING");
            body.set(mapper.writeValueAsString(Map.of("jobId", job, "attemptNo", 1, "status", "RUNNING")));
            forceLookup(set);
            dispatcher.runDueJobs().block(TIMEOUT);
            assertThat(jobStatus(set)).isEqualTo("DISPATCHED");
            assertGeneration(set, "DISPATCHED", null);

            boolean success = outcome.equals("성공");
            String terminal = success ? "SUCCEEDED" : "FAILED";
            var result = new java.util.HashMap<String, Object>(Map.of("jobId", job, "attemptNo", 1, "status", terminal));
            if (success) {
                result.put("basePromptVersion", "v1");
                result.put("personas", db.sql("SELECT persona_id FROM personas WHERE project_id=:p")
                        .bind("p", project).mapValue(Long.class).all()
                        .map(id -> new Member(id, "프롬프트", questions("질문"))).collectList().block(TIMEOUT));
            } else {
                result.put("errorCode", "GENERATION_FAILED");
            }
            body.set(mapper.writeValueAsString(result));
            forceLookup(set);
            dispatcher.runDueJobs().block(TIMEOUT);
            assertThat(jobStatus(set)).isEqualTo(terminal);
            assertGeneration(set, terminal, success ? null : "GENERATION_FAILED");
            assertProjectStatus(success ? "READY" : "FAILED");
            get(project, owner).expectStatus().isEqualTo(success ? 200 : 409);
            forceLookup(set);
            dispatcher.runDueJobs().block(TIMEOUT);
            assertThat(gets.get()).isEqualTo(5);
            assertThat(posts.get()).isOne();
        } finally {
            server.disposeNow(TIMEOUT);
        }
    }

    @ParameterizedTest(name = "{index}. 첫 응답 {0}")
    @org.junit.jupiter.params.provider.CsvSource({"입력 거절,422", "요청 시간 초과,408", "요청 제한,429", "일시 장애,503", "응답 유실,0"})
    @DisplayName("첫 전송의 확정 거절만 실패 처리하고 불확실한 접수는 늦은 콜백으로 복구한다")
    void firstDispatchRejection(String scenario, int firstStatus) {
        long set = registerInitialSet();
        UUID job = db.sql("SELECT persona_generation_job_id FROM persona_generation_jobs WHERE persona_set_id=:s")
                .bind("s", set).mapValue(UUID.class).one().block(TIMEOUT);
        db.sql("INSERT INTO project_document_jobs(project_id,status,files) VALUES (:p,'SUCCEEDED','[]')")
                .bind("p", project).then().block(TIMEOUT);
        var posts = new java.util.concurrent.atomic.AtomicInteger();
        var gets = new java.util.concurrent.atomic.AtomicInteger();
        var server = HttpServer.create().host("127.0.0.1").port(0).handle((req, res) -> {
            if ("GET".equals(req.method().name())) {
                if (req.uri().contains(job.toString())) gets.incrementAndGet();
                return res.status(404).send();
            }
            return req.receive().aggregate().asString().flatMap(payload -> {
                if (!payload.contains(job.toString())) return res.status(503).send().then();
                int status = posts.incrementAndGet() == 1 ? firstStatus : 422;
                if (status == 0) return Mono.<Void>never();
                return res.status(status).send().then();
            });
        }).bindNow(TIMEOUT);
        try {
            var dispatcher = personaDispatcher(server.port());
            dispatcher.runDueJobs().block(TIMEOUT);
            forceLookup(set);
            dispatcher.runDueJobs().block(TIMEOUT);
            if (firstStatus == 422) {
                assertThat(posts.get()).isOne();
                assertThat(jobStatus(set)).isEqualTo("FAILED");
                assertProjectStatus("FAILED");
                assertThat(db.sql("""
                        SELECT error_code FROM persona_generation_jobs
                        WHERE persona_set_id=:s AND completed_at IS NOT NULL AND dispatch_attempts=1
                        """).bind("s", set).mapValue(String.class).one().block(TIMEOUT)).isEqualTo("AI_DISPATCH_REJECTED");
            } else {
                assertThat(posts.get()).isEqualTo(2);
                assertThat(jobStatus(set)).isEqualTo("PENDING");
                assertProjectStatus("PROCESSING");
                failure(job, 1, "WORKER_FAILED").expectStatus().isNoContent();
                assertProjectStatus("FAILED");
                assertThat(db.sql("""
                        SELECT error_code FROM persona_generation_jobs
                        WHERE persona_set_id=:s AND status='FAILED' AND completed_at IS NOT NULL
                        """).bind("s", set).mapValue(String.class).one().block(TIMEOUT)).isEqualTo("WORKER_FAILED");
            }
            assertThat(gets.get()).isZero();
        } finally {
            server.disposeNow(TIMEOUT);
        }
    }

    @ParameterizedTest(name = "{index}. {0}")
    @ValueSource(strings = {"프로젝트 잠금", "휴지통 이동", "성공 콜백 선반영"})
    @DisplayName("첫 확정 거절을 저장하고 프로젝트가 처리 가능해지면 재전송 없이 해소한다")
    void recoversRecordedDispatchRejection(String scenario) {
        long set = registerInitialSet();
        UUID job = db.sql("SELECT persona_generation_job_id FROM persona_generation_jobs WHERE persona_set_id=:s")
                .bind("s", set).mapValue(UUID.class).one().block(TIMEOUT);
        db.sql("INSERT INTO project_document_jobs(project_id,status,files) VALUES (:p,'SUCCEEDED','[]')")
                .bind("p", project).then().block(TIMEOUT);

        var posts = new AtomicInteger();
        var received = Sinks.<Void>one();
        var respond = Sinks.<Void>one();
        var server = HttpServer.create().host("127.0.0.1").port(0).handle((req, res) ->
                req.receive().aggregate().asString().flatMap(payload -> {
                    if (!payload.contains(job.toString())) return res.status(503).send().then();
                    posts.incrementAndGet();
                    received.tryEmitEmpty();
                    return respond.asMono().then(res.status(422).send().then());
                })).bindNow(TIMEOUT);

        boolean trashed = "휴지통 이동".equals(scenario);
        try {
            var dispatcher = personaDispatcher(server.port());
            var dispatch = Mono.fromFuture(dispatcher.runDueJobs().toFuture(), true);
            assertThat(Mono.firstWithSignal(received.asMono().thenReturn(true), dispatch.thenReturn(false))
                    .block(TIMEOUT)).as("모의 AI가 현재 작업의 첫 전송을 받는다").isTrue();
            var holder = Mono.from(connections.create()).block(TIMEOUT);
            try {
                if (trashed) {
                    projects.delete(owner, project).block(TIMEOUT);
                } else {
                    Mono.from(holder.beginTransaction()).block(TIMEOUT);
                    Mono.from(holder.createStatement("SELECT id FROM projects WHERE id=$1 FOR UPDATE")
                            .bind(0, project).execute()).flatMapMany(Result::getRowsUpdated).then().block(TIMEOUT);
                }
                respond.emitEmpty(Sinks.EmitFailureHandler.FAIL_FAST);
                dispatch.block(TIMEOUT);
                assertThat(rejectionRecorded(job)).isTrue();
                assertThat(jobStatus(set)).isEqualTo("PENDING");
                assertThat(db.sql("""
                        SELECT NOT (next_dispatch_at <= now())
                        FROM persona_generation_jobs WHERE persona_generation_job_id=:job
                        """).bind("job", job).mapValue(Boolean.class).one().block(TIMEOUT)).isTrue();
                dispatcher.runDueJobs().block(TIMEOUT);
                assertThat(rejectionRecorded(job)).isTrue();
                assertThat(posts.get()).isOne();
            } finally {
                if (!trashed) Mono.from(holder.rollbackTransaction()).then(Mono.from(holder.close())).block(TIMEOUT);
                else Mono.from(holder.close()).block(TIMEOUT);
            }

            if (trashed) projects.restore(owner, project).block(TIMEOUT);
            boolean callbackFirst = "성공 콜백 선반영".equals(scenario);
            if (callbackFirst) {
                var people = db.sql("SELECT persona_id FROM persona_set_members WHERE persona_set_id=:s")
                        .bind("s", set).mapValue(Long.class).all()
                        .map(id -> new Member(id, "위원 프롬프트", questions("예상 질문")))
                        .collectList().block(TIMEOUT);
                callback(job, new PersonaGenerationResult(1, "SUCCEEDED", "v1", people, null), "test-persona-worker")
                        .expectStatus().isNoContent();
            }

            // 새 디스패처도 DB에 남긴 거절을 처리하고, 여러 파드가 동시에 돌아도 재전송하지 않는다.
            Mono.when(personaDispatcher(server.port()).runDueJobs(), dispatcher.runDueJobs()).block(TIMEOUT);
            assertThat(jobStatus(set)).isEqualTo(callbackFirst ? "SUCCEEDED" : "FAILED");
            assertProjectStatus(callbackFirst ? "READY" : "FAILED");
            assertThat(rejectionRecorded(job)).isFalse();
            if (!callbackFirst) assertGeneration(set, "FAILED", "AI_DISPATCH_REJECTED");
            assertThat(posts.get()).isOne();
        } finally {
            server.disposeNow(TIMEOUT);
        }
    }

    @ParameterizedTest(name = "{index}. {0}")
    @ValueSource(strings = {"이전 전송 번호", "이전 생성 시도"})
    @DisplayName("새 선점 이후 도착한 첫 응답이 현재 대기 작업을 실패로 바꾸지 않는다")
    void ignoresStaleFirstRejection(String scenario) {
        long set = registerInitialSet();
        int attempt = "이전 생성 시도".equals(scenario) ? 2 : 1;
        int dispatch = "이전 전송 번호".equals(scenario) ? 2 : 1;
        UUID job = db.sql("""
                UPDATE persona_generation_jobs SET attempt_no=:attempt, dispatch_attempts=:dispatch
                WHERE persona_set_id=:set RETURNING persona_generation_job_id
                """).bind("attempt", attempt).bind("dispatch", dispatch).bind("set", set)
                .mapValue(UUID.class).one().block(TIMEOUT);

        dispatchJobs.recordRejection(new PersonaDispatchRepository.Claim(job, 1, 1, "{}")).block(TIMEOUT);
        assertThat(rejectionRecorded(job)).isFalse();
        assertThat(jobStatus(set)).isEqualTo("PENDING");
        assertProjectStatus("PROCESSING");

        failure(job, attempt, "WORKER_FAILED").expectStatus().isNoContent();
        assertGeneration(set, "FAILED", "WORKER_FAILED");
    }

    @Test
    @DisplayName("거절 반영 하나가 실패해도 다른 작업을 완료하고 실패 작업은 대기 후 재시도한다")
    void isolatesRejectedJobs() {
        long blockedSet = registerInitialSet();
        UUID blocked = markPersonaJobSent(blockedSet);
        long healthyProject = createProject(owner);
        long healthySet = db.sql("INSERT INTO persona_sets(project_id) VALUES (:p) RETURNING persona_set_id")
                .bind("p", healthyProject).mapValue(Long.class).one().block(TIMEOUT);
        UUID healthy = db.sql("""
                INSERT INTO persona_generation_jobs(persona_set_id,dispatch_attempts)
                VALUES (:set,1) RETURNING persona_generation_job_id
                """).bind("set", healthySet).mapValue(UUID.class).one().block(TIMEOUT);
        for (UUID job : List.of(blocked, healthy)) {
            assertThat(dispatchJobs.recordRejection(new PersonaDispatchRepository.Claim(job, 1, 1, "{}"))
                    .block(TIMEOUT)).isTrue();
        }

        String constraint = "test_rejection_block_" + project;
        db.sql("ALTER TABLE projects ADD CONSTRAINT " + constraint
                + " CHECK (id <> " + project + " OR status <> 'FAILED')").then().block(TIMEOUT);
        var dispatcher = personaDispatcher(1);
        try {
            dispatcher.runDueJobs().block(TIMEOUT);
            assertThat(jobStatus(healthySet)).isEqualTo("FAILED");
            assertThat(jobStatus(blockedSet)).isEqualTo("PENDING");
            assertProjectStatus("PROCESSING");
            assertThat(db.sql("""
                    SELECT dispatch_rejection_retry_at > now() FROM persona_generation_jobs
                    WHERE persona_generation_job_id=:job
                    """).bind("job", blocked).mapValue(Boolean.class).one().block(TIMEOUT)).isTrue();
        } finally {
            db.sql("ALTER TABLE projects DROP CONSTRAINT " + constraint).then().block(TIMEOUT);
        }
        dispatcher.runDueJobs().block(TIMEOUT);
        assertThat(jobStatus(blockedSet)).isEqualTo("PENDING");
        db.sql("UPDATE persona_generation_jobs SET dispatch_rejection_retry_at=now() WHERE persona_generation_job_id=:job")
                .bind("job", blocked).then().block(TIMEOUT);
        dispatcher.runDueJobs().block(TIMEOUT);
        assertThat(jobStatus(blockedSet)).isEqualTo("FAILED");
        assertProjectStatus("FAILED");
    }

    @Test
    @DisplayName("새 전송 선점이 실패해도 저장된 거절을 처리한다")
    void recoversRejectionWhenDispatchClaimFails() {
        long rejectedSet = registerInitialSet();
        UUID rejected = markPersonaJobSent(rejectedSet);
        assertThat(dispatchJobs.recordRejection(new PersonaDispatchRepository.Claim(rejected, 1, 1, "{}"))
                .block(TIMEOUT)).isTrue();
        long other = createProject(owner);
        var otherDrafts = drafts.stream()
                .map(d -> new PersonaDraft(d.name(), d.positionId(), d.fieldId(), null, d.genderId(), d.affinityId()))
                .toList();
        long dueSet = service.registerInitialSet(other, otherDrafts).block(TIMEOUT);
        db.sql("INSERT INTO project_document_jobs(project_id,status,files) VALUES (:p,'SUCCEEDED','[]')")
                .bind("p", other).then().block(TIMEOUT);
        String constraint = "test_dispatch_claim_" + dueSet;
        db.sql("ALTER TABLE persona_generation_jobs ADD CONSTRAINT " + constraint
                + " CHECK (persona_set_id <> " + dueSet + " OR dispatch_attempts = 0)").then().block(TIMEOUT);
        try {
            assertThatThrownBy(() -> personaDispatcher(1).runDueJobs().block(TIMEOUT))
                    .hasStackTraceContaining(constraint);
            assertThat(jobStatus(dueSet)).isEqualTo("PENDING");
            assertThat(jobStatus(rejectedSet)).isEqualTo("FAILED");
            assertProjectStatus("FAILED");
        } finally {
            db.sql("ALTER TABLE persona_generation_jobs DROP CONSTRAINT " + constraint).then().block(TIMEOUT);
        }
    }

    private boolean rejectionRecorded(UUID job) {
        return db.sql("""
                SELECT dispatch_rejection_retry_at IS NOT NULL FROM persona_generation_jobs
                WHERE persona_generation_job_id=:job
                """)
                .bind("job", job).mapValue(Boolean.class).one().block(TIMEOUT);
    }

    private void forceLookup(long set) {
        db.sql("UPDATE persona_generation_jobs SET next_dispatch_at=now() WHERE persona_set_id=:s")
                .bind("s", set).then().block(TIMEOUT);
    }

    private String jobStatus(long set) {
        return db.sql("SELECT status::text FROM persona_generation_jobs WHERE persona_set_id=:s")
                .bind("s", set).mapValue(String.class).one().block(TIMEOUT);
    }

    @Test
    @DisplayName("활성 커스텀 분야를 추가해도 기존 필수 분야 다섯 명을 등록한다")
    void customFieldDoesNotExpandInitialSet() {
        lookup("persona_fields", "persona_field_id", "커스텀 분야");
        registerInitialSet();
        assertCounts(5, 1, 5, 1);
    }

    @Test
    @DisplayName("커스텀 분야는 최초 구성에서 거절하고 DB에서 필수 분야로 교체하면 허용한다")
    void databaseDefinesRequiredFields() {
        long custom = lookup("persona_fields", "persona_field_id", "커스텀 분야");
        long previous = field(4);
        drafts.set(4, new PersonaDraft("위원4", position, custom, null, gender, affinity));
        assertThatThrownBy(this::registerInitialSet).isInstanceOfSatisfying(ResponseStatusException.class,
                e -> assertThat(e.getStatusCode().value()).isEqualTo(400));
        assertCounts(0, 0, 0, 0);
        var swap = db.sql("""
                UPDATE persona_fields SET required_for_initial = (persona_field_id = :required)
                WHERE persona_field_id IN (:old, :custom)
                """).bind("old", previous).bind("custom", custom);
        try {
            swap.bind("required", custom).then().block(TIMEOUT);
            registerInitialSet();
            assertCounts(5, 1, 5, 1);
        } finally {
            swap.bind("required", previous).then().block(TIMEOUT);
        }
    }

    @Test
    @DisplayName("등록 후 분야를 비활성화하고 필수 지정을 풀어도 기존 구성의 재등록과 콜백은 성공한다")
    void pendingJobUsesRegisteredPersonas() {
        long set = registerInitialSet();
        long changed = field(4);
        var update = db.sql("""
                UPDATE persona_fields SET required_for_initial=:enabled, is_active=:enabled WHERE persona_field_id=:id
                """).bind("id", changed);
        try {
            update.bind("enabled", false).then().block(TIMEOUT);
            assertThat(registerInitialSet()).isEqualTo(set);
            UUID job = db.sql("""
                    UPDATE persona_generation_jobs SET dispatch_attempts=1 WHERE persona_set_id=:s
                    RETURNING persona_generation_job_id
                    """).bind("s", set).mapValue(UUID.class).one().block(TIMEOUT);
            var people = db.sql("SELECT persona_id FROM persona_set_members WHERE persona_set_id=:s")
                    .bind("s", set).mapValue(Long.class).all()
                    .map(id -> new Member(id, "위원 프롬프트", questions("질문"))).collectList().block(TIMEOUT);
            callback(job, new PersonaGenerationResult(1, "SUCCEEDED", "v1", people, null), "test-persona-worker")
                    .expectStatus().isNoContent();
            get(project, owner).expectStatus().isOk();
        } finally {
            update.bind("enabled", true).then().block(TIMEOUT);
        }
    }

    private WebTestClient.ResponseSpec failure(UUID job, int attempt, String code) {
        return callback(job, new PersonaGenerationResult(attempt, "FAILED", null, null, code), "test-persona-worker");
    }

    @Test
    @DisplayName("질문 상세를 JSONB에 보존하고 문자열 질문과 정수 우선순위를 함께 처리한다")
    void storesQuestionMetadataAndPriority() {
        long set = registerInitialSet();
        UUID job = db.sql("""
                UPDATE persona_generation_jobs SET dispatch_attempts=1 WHERE persona_set_id=:s RETURNING persona_generation_job_id
                """).bind("s", set).mapValue(UUID.class).one().block(TIMEOUT);
        var people = db.sql("SELECT persona_id FROM persona_set_members WHERE persona_set_id=:s ORDER BY persona_id")
                .bind("s", set).mapValue(Long.class).all()
                .map(id -> new Member(id, "위원 프롬프트", questions("기존 질문"))).collectList().block(TIMEOUT);
        ObjectNode result = mapper.valueToTree(new PersonaGenerationResult(1, "SUCCEEDED", "v3-draft", people, null));
        var firstQuestions = (tools.jackson.databind.node.ArrayNode) result.path("personas").get(0).path("questions");
        firstQuestions.removeAll().add("문자열 질문");
        firstQuestions.addObject().put("text", "근거가 있는 질문").put("priority", 1.9)
                .put("sampleAnswer", "답변 예시").putArray("evidence").addObject().put("page", 12);
        JsonNode evidence = mapper.readTree("""
                {"evidenceRefs":[
                  {"fileId":"101","fileType":"RFP","elementId":"element-101","page":12,"bbox":[1,2,3,4],
                   "locator":"page:12","quote":"최소  37석 확보"},
                  {"fileId":"102","fileType":"RFP","elementId":"element-102","page":7,"bbox":[5,6,7,8],
                   "locator":"page:7","quote":"복구 목표 30분"}
                ]}
                """);
        ((ObjectNode) firstQuestions.get(1)).set("meta", evidence);

        var path = "/api/internal/persona-generation-jobs/" + job + "/result";
        client.post().uri(path).headers(h -> h.setBearerAuth("test-persona-worker"))
                .bodyValue(result).exchange().expectStatus().isBadRequest();
        assertUnpublished();

        ((ObjectNode) firstQuestions.get(1)).put("priority", 0);
        client.post().uri(path).headers(h -> h.setBearerAuth("test-persona-worker"))
                .bodyValue(result).exchange().expectStatus().isNoContent();

        var rows = db.sql("""
                SELECT question_text, priority, metadata::text FROM questions WHERE persona_id=:p ORDER BY id
                """).bind("p", people.getFirst().personaId()).fetch().all().collectList().block(TIMEOUT);
        assertThat(rows).hasSize(2);
        assertThat(rows.getFirst()).containsEntry("question_text", "문자열 질문").containsEntry("priority", 1);
        assertThat(rows.getLast()).containsEntry("question_text", "근거가 있는 질문").containsEntry("priority", 0);
        assertThat(mapper.readTree((String) rows.getLast().get("metadata")))
                .isEqualTo(((ObjectNode) mapper.readTree("""
                        {"sampleAnswer":"답변 예시","evidence":[{"page":12}]}
                        """)).set("meta", evidence));
    }

    @ParameterizedTest(name = "위원 {0} 결과는 해당 위원만 저장하고 최초 구성과 기존 질문을 보존한다")
    @ValueSource(strings = {"추가", "수정"})
    void storesOnlyCustomPersonaResults(String change) {
        long initialSet = registerInitialSet();
        var original = db.sql("SELECT persona_id FROM persona_set_members WHERE persona_set_id=:s ORDER BY display_order")
                .bind("s", initialSet).mapValue(Long.class).all()
                .map(id -> new Member(id, "기존 프롬프트 " + id, questions("기존 질문 " + id)))
                .collectList().block(TIMEOUT);
        UUID initialJob = markPersonaJobSent(initialSet);
        callback(initialJob, new PersonaGenerationResult(1, "SUCCEEDED", "v1", original, null), "test-persona-worker")
                .expectStatus().isNoContent();

        var input = new PersonaDraft("새 설정", position, field(0), specialty, gender, affinity);
        long sourcePersona = original.getFirst().personaId();
        var revision = ("추가".equals(change) ? service.addMember(project, owner, initialSet, input)
                : service.reviseMember(project, owner, initialSet, sourcePersona, input)).block(TIMEOUT);
        long customSet = revision.setId();
        UUID customJob = markPersonaJobSent(customSet);
        long newPersona = db.sql("""
                SELECT p.persona_id FROM persona_set_members m JOIN personas p USING (persona_id)
                WHERE m.persona_set_id=:s AND p.prompt IS NULL
                """).bind("s", customSet).mapValue(Long.class).one().block(TIMEOUT);
        var preserved = original.getLast();
        var generated = new Member(newPersona, "커스텀 프롬프트", questions("커스텀 질문"));
        var wrongResult = new PersonaGenerationResult(1, "SUCCEEDED", "v2", List.of(generated, preserved), null);
        var success = new PersonaGenerationResult(1, "SUCCEEDED", "v2", List.of(generated), null);

        callback(customJob, wrongResult, "test-persona-worker").expectStatus().isEqualTo(409);
        assertThat(jobStatus(customSet)).isEqualTo("PENDING");
        assertThat(db.sql("SELECT count(*) FROM questions WHERE persona_id=:p")
                .bind("p", newPersona).mapValue(Long.class).one().block(TIMEOUT)).isZero();
        callback(customJob, success, "test-persona-worker").expectStatus().isNoContent();
        callback(customJob, success, "test-persona-worker").expectStatus().isNoContent();
        failure(customJob, 1, "LATE_ERROR").expectStatus().isEqualTo(409);

        assertThat(jobStatus(customSet)).isEqualTo("SUCCEEDED");
        get(project, owner).expectStatus().isOk().expectBody()
                .jsonPath("$.data.personaSetId").isEqualTo(Long.toString(initialSet));
        for (var member : java.util.stream.Stream.concat(original.stream(), success.personas().stream()).toList()) {
            var row = db.sql("""
                    SELECT p.prompt, q.question_text FROM personas p JOIN questions q USING (persona_id)
                    WHERE p.persona_id=:id
                    """).bind("id", member.personaId()).fetch().all().collectList().block(TIMEOUT);
            assertThat(row).containsExactly(Map.of("prompt", member.prompt(), "question_text", member.questions().getFirst().text()));
        }
    }

    @ParameterizedTest(name = "위원 {0} 작업은 해당 위원만 전송하고 결과를 복구한 뒤 세션을 시작한다")
    @ValueSource(strings = {"추가", "수정"})
    void dispatchesAndRecoversCustomPersona(String change) {
        long initialSet = registerInitialSet();
        publish(initialSet);
        db.sql("""
                INSERT INTO questions(persona_id,question_text)
                SELECT persona_id,'기존 질문' FROM persona_set_members WHERE persona_set_id=:s
                """).bind("s", initialSet).then().block(TIMEOUT);
        String storageKey = "projects/" + project + "/files/101/source.pdf";
        var submitted = mapper.createObjectNode()
                .put("fileId", "101").put("fileType", "RFP").put("storageKey", storageKey);
        var files = mapper.createArrayNode().add(submitted);
        db.sql("""
                INSERT INTO project_document_jobs(project_id,status,files)
                VALUES (:p,'SUCCEEDED',CAST(:files AS jsonb))
                """).bind("p", project).bind("files", mapper.writeValueAsString(files)).then().block(TIMEOUT);
        var originals = db.sql("SELECT persona_id FROM persona_set_members WHERE persona_set_id=:s ORDER BY display_order")
                .bind("s", initialSet).mapValue(Long.class).all().collectList().block(TIMEOUT);
        long sourcePersona = originals.getFirst();
        boolean added = "추가".equals(change);
        var input = new PersonaDraft(change + " 위원", position, field(0), specialty, gender, affinity);
        long customSet = (added ? service.addMember(project, owner, initialSet, input)
                : service.reviseMember(project, owner, initialSet, sourcePersona, input)).block(TIMEOUT).setId();
        createSessionFromSet(customSet).expectStatus().isEqualTo(409);
        UUID job = db.sql("SELECT persona_generation_job_id FROM persona_generation_jobs WHERE persona_set_id=:s")
                .bind("s", customSet).mapValue(UUID.class).one().block(TIMEOUT);
        long persona = db.sql("""
                SELECT persona_id FROM persona_set_members m JOIN personas p USING (persona_id)
                WHERE m.persona_set_id=:s AND p.prompt IS NULL
                """).bind("s", customSet).mapValue(Long.class).one().block(TIMEOUT);
        var result = new PersonaGenerationResult(1, "SUCCEEDED", "v2",
                List.of(new Member(persona, "신규 프롬프트", questions("신규 질문"))), null);
        byte[] response = personaLookupPayload(job, result);
        var posts = new CopyOnWriteArrayList<String>();
        var gets = new CopyOnWriteArrayList<String>();
        String path = "/internal/persona-generation-jobs";
        String lookup = path + "/" + job + "?attemptNo=1";
        var server = HttpServer.create().host("127.0.0.1").port(0).handle((req, reply) -> {
            if (!"Bearer persona-test".equals(req.requestHeaders().get("Authorization"))) {
                return reply.status(403).send();
            }
            if ("POST".equals(req.method().name()) && path.equals(req.uri())) {
                return req.receive().aggregate().asString().flatMap(body -> {
                    posts.add(body);
                    return posts.size() == 1 ? Mono.never() : reply.status(202).send().then();
                });
            }
            if ("GET".equals(req.method().name()) && lookup.equals(req.uri())) {
                gets.add(req.uri());
                return reply.header("Content-Type", MediaType.APPLICATION_JSON_VALUE).sendByteArray(Mono.just(response));
            }
            return reply.status(404).send();
        }).bindNow(TIMEOUT);
        try {
            var dispatcher = personaDispatcher(server.port());
            dispatcher.runDueJobs().block(TIMEOUT);
            assertThat(posts).hasSize(1);
            assertThat(jobStatus(customSet)).isEqualTo("PENDING");
            forceLookup(customSet);
            dispatcher.runDueJobs().block(TIMEOUT);
            assertThat(posts).containsExactly(posts.getFirst(), posts.getFirst());
            var payload = mapper.readTree(posts.getFirst());
            assertThat(payload.path("jobId").asString()).isEqualTo(job.toString());
            assertThat(payload.path("attemptNo").asInt()).isOne();
            assertThat(payload.path("projectId").asString()).isEqualTo(Long.toString(project));
            assertThat(payload.path("personaSetId").asString()).isEqualTo(Long.toString(customSet));
            assertThat(payload.path("files").values()).containsExactly(submitted);
            assertThat(payload.path("personas").size()).isOne();
            assertThat(payload.path("personas").get(0).path("personaId").asString()).isEqualTo(Long.toString(persona));
            assertThat(payload.path("personas").get(0).path("name").asString()).isEqualTo(input.name());
            assertThat(payload.path("personas").get(0).path("specialty").asString()).isEqualTo("세부분야");
            assertThat(jobStatus(customSet)).isEqualTo("DISPATCHED");
            createSessionFromSet(customSet).expectStatus().isEqualTo(409);
            assertThat(gets).isEmpty();
            forceLookup(customSet);
            dispatcher.runDueJobs().block(TIMEOUT);

            assertThat(gets).containsExactly(lookup);
            assertThat(jobStatus(customSet)).isEqualTo("SUCCEEDED");
            assertThat(db.sql("SELECT type FROM user_notifications WHERE user_id=:u AND project_id=:p AND payload->>'personaSetId'=CAST(:s AS text)")
                    .bind("u", owner).bind("p", project).bind("s", customSet)
                    .mapValue(String.class).all().collectList().block(TIMEOUT)).containsExactly("QUESTIONS_READY");
            assertThat(db.sql("SELECT question_text FROM questions WHERE persona_id=:p").bind("p", persona)
                    .mapValue(String.class).all().collectList().block(TIMEOUT)).containsExactly("신규 질문");
            assertThat(db.sql("""
                    SELECT count(*) FROM questions q JOIN persona_set_members m USING (persona_id)
                    WHERE m.persona_set_id=:s AND q.question_text='기존 질문'
                    """).bind("s", initialSet).mapValue(Long.class).one().block(TIMEOUT)).isEqualTo(5);
            get(project, owner).expectStatus().isOk().expectBody()
                    .jsonPath("$.data.personaSetId").isEqualTo(Long.toString(initialSet));

            var body = createSessionFromSet(customSet).expectStatus().isCreated().expectBody().returnResult().getResponseBody();
            long sessionId = Long.parseLong(mapper.readTree(body).path("data").path("sessionId").asString());
            var started = sessionService.start(sessionId, owner, 0).block(TIMEOUT);
            assertThat(started.personaSetId()).isEqualTo(Long.toString(customSet));
            var expectedQuestions = new HashMap<String, String>();
            for (long original : originals) {
                if (added || original != sourcePersona) expectedQuestions.put(Long.toString(original), "기존 질문");
            }
            expectedQuestions.put(Long.toString(persona), "신규 질문");
            assertThat(started.participantPersonaIds()).containsExactlyInAnyOrderElementsOf(expectedQuestions.keySet());
            var startQuestions = mapper.readTree(sessionService.findStartQuestions(sessionId).block(TIMEOUT));
            assertThat(startQuestions.isArray()).isTrue();
            assertThat(startQuestions.size()).isEqualTo(expectedQuestions.size());
            assertThat(startQuestions.valueStream().collect(Collectors.toMap(
                    question -> question.path("personaId").asString(), question -> question.path("text").asString())))
                    .isEqualTo(expectedQuestions);
        } finally {
            server.disposeNow(TIMEOUT);
        }
    }

    private WebTestClient.ResponseSpec createSessionFromSet(long setId) {
        return createSession(Map.of("projectId", project, "personaSetId", setId));
    }

    private WebTestClient.ResponseSpec createSession(Map<String, Long> request) {
        var csrf = client.get().uri("/api/user/csrf").exchange().expectStatus().isOk().expectBody().returnResult();
        var data = mapper.readTree(csrf.getResponseBody()).path("data");
        return client.post().uri("/api/sessions").headers(h -> h.setBearerAuth(jwt.createAccessToken(owner, 0)))
                .cookie("XSRF-TOKEN", csrf.getResponseCookies().getFirst("XSRF-TOKEN").getValue())
                .header(data.path("headerName").asString(), data.path("token").asString())
                .bodyValue(request).exchange();
    }

    private UUID markPersonaJobSent(long setId) {
        return db.sql("""
                UPDATE persona_generation_jobs SET dispatch_attempts=1 WHERE persona_set_id=:s
                RETURNING persona_generation_job_id
                """).bind("s", setId).mapValue(UUID.class).one().block(TIMEOUT);
    }

    private WebTestClient.ResponseSpec callback(UUID job, PersonaGenerationResult result, String token) {
        return client.post().uri("/api/internal/persona-generation-jobs/{id}/result", job)
                .headers(h -> h.setBearerAuth(token)).bodyValue(result).exchange();
    }

    @Test
    @DisplayName("256KB를 넘는 페르소나 콜백의 질문과 근거를 빠짐없이 저장한다")
    void acceptsLargePersonaCallback() {
        long set = registerInitialSet();
        UUID job = db.sql("""
                UPDATE persona_generation_jobs SET dispatch_attempts=1 WHERE persona_set_id=:s
                RETURNING persona_generation_job_id
                """).bind("s", set).mapValue(UUID.class).one().block(TIMEOUT);
        var result = largePersonaResult(set, 210);
        byte[] payload = mapper.writeValueAsBytes(result);
        assertLargePersonaPayload(payload);

        client.post().uri("/api/internal/persona-generation-jobs/{id}/result", job)
                .headers(headers -> headers.setBearerAuth("test-persona-worker"))
                .contentType(MediaType.APPLICATION_JSON).bodyValue(payload)
                .exchange().expectStatus().isNoContent();

        assertStoredLargePersonaResult(set, result);
    }

    @Test
    @DisplayName("콜백이 유실되면 256KB를 넘는 GET 결과에서 질문과 근거를 모두 복구한다")
    void recoversLargePersonaResultWithoutCallback() {
        long set = registerInitialSet();
        UUID job = schedulePersonaLookup(set);
        var result = largePersonaResult(set, 210);
        byte[] payload = personaLookupPayload(job, result);
        assertLargePersonaPayload(payload);

        recoverPersonaResult(job, payload);

        assertStoredLargePersonaResult(set, result);
    }

    @Test
    @ExtendWith(OutputCaptureExtension.class)
    @DisplayName("2MiB를 넘는 GET 결과는 거절하고 질문을 저장하지 않는다")
    void rejectsOversizedPersonaLookup(CapturedOutput output) {
        long set = registerInitialSet();
        UUID job = schedulePersonaLookup(set);
        byte[] payload = personaLookupPayload(job, largePersonaResult(set, 1_460));
        assertThat(payload.length).isGreaterThan(PERSONA_CODEC_LIMIT_BYTES);

        recoverPersonaResult(job, payload);

        assertThat(output.getAll()).contains("jobId=" + job + " attemptNo=1 error=DataBufferLimitException");
        assertThat(db.sql("""
                SELECT count(*) FROM questions q
                JOIN persona_set_members m ON m.persona_id=q.persona_id
                WHERE m.persona_set_id=:set
                """).bind("set", set).mapValue(Long.class).one().block(TIMEOUT)).isZero();
        assertThat(jobStatus(set)).isEqualTo("DISPATCHED");
        assertUnpublished();
    }

    private UUID schedulePersonaLookup(long set) {
        return db.sql("""
                UPDATE persona_generation_jobs SET status='DISPATCHED', dispatch_attempts=1, next_dispatch_at=now()
                WHERE persona_set_id=:set RETURNING persona_generation_job_id
                """).bind("set", set).mapValue(UUID.class).one().block(TIMEOUT);
    }

    private byte[] personaLookupPayload(UUID job, PersonaGenerationResult result) {
        ObjectNode response = mapper.valueToTree(result);
        response.put("jobId", job.toString());
        return mapper.writeValueAsBytes(response);
    }

    private void recoverPersonaResult(UUID job, byte[] payload) {
        var requests = new CopyOnWriteArrayList<String>();
        String path = "/internal/persona-generation-jobs/" + job + "?attemptNo=1";
        var server = HttpServer.create().host("127.0.0.1").port(0).handle((request, reply) -> {
            if (!path.equals(request.uri())) {
                return reply.status(404).send();
            }
            requests.add(request.method().name() + " " + request.uri());
            if (!"Bearer persona-test".equals(request.requestHeaders().get("Authorization"))) {
                return reply.status(403).send();
            }
            if (!"GET".equals(request.method().name())) {
                return reply.status(404).send();
            }
            return reply.header("Content-Type", MediaType.APPLICATION_JSON_VALUE).sendByteArray(Mono.just(payload));
        }).bindNow(TIMEOUT);
        try {
            assertUnpublished();
            var dispatcher = personaDispatcher(server.port());
            dispatcher.runDueJobs().block(TIMEOUT);

            assertThat(requests).containsExactly("GET " + path);
        } finally {
            server.disposeNow(TIMEOUT);
        }
    }

    private PersonaDispatcher personaDispatcher(int port) {
        return new PersonaDispatcher(dispatchJobs, personaResults, URI.create("ws://127.0.0.1:" + port),
                "persona-test", Duration.ofMinutes(2), Duration.ofMinutes(1), responseBufferSize);
    }

    private PersonaGenerationResult largePersonaResult(long set, int quoteRepetitions) {
        String quote = "제안서 문서 근거 ".repeat(quoteRepetitions);
        int questionsPerMember = 12;
        var members = db.sql("SELECT persona_id FROM persona_set_members WHERE persona_set_id=:s ORDER BY persona_id")
                .bind("s", set).mapValue(Long.class).all()
                .map(id -> new Member(id, "프롬프트 " + id, IntStream.rangeClosed(1, questionsPerMember)
                        .mapToObj(index -> {
                            var metadata = mapper.createObjectNode();
                            metadata.putArray("evidence").addObject().put("quote", quote + index);
                            return new GeneratedQuestion("문서 검토 질문 " + index, 1, metadata);
                        }).toList()))
                .collectList().block(TIMEOUT);
        return new PersonaGenerationResult(1, "SUCCEEDED", "v1", members, null);
    }

    private static void assertLargePersonaPayload(byte[] payload) {
        assertThat(payload.length).isGreaterThan(256 * 1024).isLessThan(PERSONA_CODEC_LIMIT_BYTES);
    }

    private void assertStoredLargePersonaResult(long set, PersonaGenerationResult result) {
        var saved = db.sql("""
                SELECT q.question_text, q.priority, q.metadata::text AS metadata FROM questions q
                JOIN persona_set_members m ON m.persona_id = q.persona_id
                WHERE m.persona_set_id = :set
                ORDER BY m.persona_id, q.id
                """).bind("set", set)
                .map((row, columns) -> new GeneratedQuestion(row.get("question_text", String.class),
                        row.get("priority", Integer.class), (ObjectNode) mapper.readTree(row.get("metadata", String.class))))
                .all().collectList().block(TIMEOUT);
        assertThat(saved).hasSize(60).containsExactlyElementsOf(result.personas().stream()
                .flatMap(member -> member.questions().stream())
                .toList());
        assertThat(jobStatus(set)).isEqualTo("SUCCEEDED");
    }

    @Test
    @DisplayName("인증된 현재 결과만 질문과 함께 공개하고 재전송은 질문을 중복 저장하지 않는다")
    void publishesOnlyCompleteResult() {
        long set = registerInitialSet();
        UUID job = db.sql("""
                UPDATE persona_generation_jobs SET dispatch_attempts=1 WHERE persona_set_id=:s
                RETURNING persona_generation_job_id
                """).bind("s", set).mapValue(UUID.class).one().block(TIMEOUT);
        var people = db.sql("SELECT persona_id FROM personas WHERE project_id=:p ORDER BY persona_id")
                .bind("p", project).mapValue(Long.class).all()
                .map(id -> new Member(id, "프롬프트 " + id, questions("질문 " + id, "추가 질문")))
                .collectList().block(TIMEOUT);
        var success = new PersonaGenerationResult(1, "SUCCEEDED", "v1", people, null);
        callback(job, success, jwt.createAccessToken(owner, 0)).expectStatus().isUnauthorized();
        callback(job, new PersonaGenerationResult(1, "SUCCEEDED", "v1", people.subList(0, 4), null), "test-persona-worker")
                .expectStatus().isBadRequest();
        var invalid = new ArrayList<>(people);
        var last = people.getLast();
        invalid.set(4, new Member(last.personaId(), last.prompt(), List.of()));
        callback(job, new PersonaGenerationResult(1, "SUCCEEDED", "v1", invalid, null), "test-persona-worker")
                .expectStatus().isBadRequest();
        invalid.set(4, new Member(Long.MAX_VALUE, last.prompt(), last.questions()));
        callback(job, new PersonaGenerationResult(1, "SUCCEEDED", "v1", invalid, null), "test-persona-worker")
                .expectStatus().isEqualTo(409);
        get(project, owner).expectStatus().isEqualTo(409);
        assertUnpublished();
        assertProjectStatus("PROCESSING");
        // 질문과 작업 성공을 저장한 뒤 READY 갱신에서 실패하면 전체가 롤백된다.
        String constraint = "test_reject_project_ready_" + project;
        db.sql("ALTER TABLE projects ADD CONSTRAINT " + constraint
                + " CHECK (id <> " + project + " OR status <> 'READY') NOT VALID").then().block(TIMEOUT);
        try {
            callback(job, success, "test-persona-worker").expectStatus().isEqualTo(500);
            assertUnpublished();
            assertProjectStatus("PROCESSING");
            assertThat(db.sql("""
                    SELECT status='PENDING' AND completed_at IS NULL AND base_prompt_version IS NULL
                    FROM persona_generation_jobs WHERE persona_set_id=:s
                    """).bind("s", set).mapValue(Boolean.class).one().block(TIMEOUT)).isTrue();
            assertThat(db.sql("""
                    SELECT count(*) FROM personas p LEFT JOIN questions q ON q.persona_id=p.persona_id
                    WHERE p.project_id=:p AND (p.prompt IS NOT NULL OR q.id IS NOT NULL)
                    """).bind("p", project).mapValue(Long.class).one().block(TIMEOUT)).isZero();
        } finally {
            db.sql("ALTER TABLE projects DROP CONSTRAINT " + constraint).then().block(TIMEOUT);
        }
        callback(job, success, "test-persona-worker").expectStatus().isNoContent();
        callback(job, success, "test-persona-worker").expectStatus().isNoContent();
        failure(job, 1, "LATE_ERROR").expectStatus().isEqualTo(409);
        dispatchJobs.recordRejection(new PersonaDispatchRepository.Claim(job, 1, 1, "{}")).block(TIMEOUT);
        assertThat(rejectionRecorded(job)).isFalse();
        assertProjectStatus("READY");
        get(project, owner).expectStatus().isOk().expectBody().jsonPath("$.data.personaSetId").isEqualTo(Long.toString(set));
        for (var member : people) {
            assertThat(db.sql("SELECT question_text FROM questions WHERE persona_id=:id ORDER BY id")
                    .bind("id", member.personaId()).mapValue(String.class).all().collectList().block(TIMEOUT))
                    .isEqualTo(member.questions().stream().map(GeneratedQuestion::text).toList());
        }
        assertThat(db.sql("SELECT base_prompt_version FROM persona_generation_jobs WHERE persona_set_id=:s")
                .bind("s", set).mapValue(String.class).one().block(TIMEOUT)).isEqualTo("v1");
    }

    @Test
    @DisplayName("프로젝트 잠금 중에는 503, 해제 후 같은 결과를 두 번 보내도 위원별 질문은 한 번만 저장된다")
    void retriesAfterProjectLockTimeout() {
        long set = registerInitialSet();
        UUID job = db.sql("""
                UPDATE persona_generation_jobs SET status='DISPATCHED', dispatch_attempts=1 WHERE persona_set_id=:s
                RETURNING persona_generation_job_id
                """).bind("s", set).mapValue(UUID.class).one().block(TIMEOUT);
        var people = db.sql("SELECT persona_id FROM persona_set_members WHERE persona_set_id=:s")
                .bind("s", set).mapValue(Long.class).all()
                .map(id -> new Member(id, "프롬프트 " + id, questions("질문 " + id))).collectList().block(TIMEOUT);
        var success = new PersonaGenerationResult(1, "SUCCEEDED", "v1", people, null);
        var holder = Mono.from(connections.create()).block(TIMEOUT);
        try {
            Mono.from(holder.beginTransaction()).block(TIMEOUT);
            Mono.from(holder.createStatement("SELECT id FROM projects WHERE id=$1 FOR UPDATE")
                    .bind(0, project).execute()).flatMapMany(Result::getRowsUpdated).then().block(TIMEOUT);
            callback(job, success, "test-persona-worker").expectStatus().isEqualTo(503);
            assertUnpublished();
            assertThat(db.sql("SELECT status::text FROM persona_generation_jobs WHERE persona_set_id=:s")
                    .bind("s", set).mapValue(String.class).one().block(TIMEOUT)).isEqualTo("DISPATCHED");
        } finally {
            try {
                Mono.from(holder.rollbackTransaction()).block(TIMEOUT);
            } finally {
                Mono.from(holder.close()).block(TIMEOUT);
            }
        }
        callback(job, success, "test-persona-worker").expectStatus().isNoContent();
        callback(job, success, "test-persona-worker").expectStatus().isNoContent();
        get(project, owner).expectStatus().isOk();
        for (Member member : people) {
            assertThat(db.sql("SELECT question_text FROM questions WHERE persona_id=:id")
                    .bind("id", member.personaId()).mapValue(String.class).all().collectList().block(TIMEOUT))
                    .isEqualTo(member.questions().stream().map(GeneratedQuestion::text).toList());
        }
    }

    @ParameterizedTest(name = "{index}. 실패 지점: {0}")
    @ValueSource(strings = {"마지막 질문", "프로젝트 공개"})
    @DisplayName("질문 저장이나 프로젝트 공개가 실패하면 결과 전체를 롤백하고 재전송을 허용한다")
    void rollsBackIncompletePublication(String checkpoint) {
        long set = registerInitialSet();
        UUID job = db.sql("""
                UPDATE persona_generation_jobs SET dispatch_attempts=1, status='DISPATCHED'
                WHERE persona_set_id=:s RETURNING persona_generation_job_id
                """).bind("s", set).mapValue(UUID.class).one().block(TIMEOUT);
        var people = db.sql("SELECT persona_id FROM personas WHERE project_id=:p ORDER BY persona_id")
                .bind("p", project).mapValue(Long.class).all()
                .map(id -> new Member(id, "위원 프롬프트", questions("예상 질문"))).collectList().block(TIMEOUT);
        var result = new PersonaGenerationResult(1, "SUCCEEDED", "v1", people, null);
        String constraint = "test_question_write_" + project;
        String table = "마지막 질문".equals(checkpoint) ? "questions" : "projects";
        String check = "questions".equals(table) ? "persona_id <> " + people.getLast().personaId()
                : "id <> " + project + " OR status <> 'READY'";
        db.sql("ALTER TABLE " + table + " ADD CONSTRAINT " + constraint + " CHECK (" + check + ")").then().block(TIMEOUT);
        try {
            callback(job, result, "test-persona-worker").expectStatus().is5xxServerError();
            assertUnpublished();
            assertProjectStatus("PROCESSING");
            assertThat(db.sql("""
                    SELECT count(*) FROM personas p LEFT JOIN questions q USING (persona_id)
                    WHERE p.project_id=:p AND (p.prompt IS NOT NULL OR q.id IS NOT NULL)
                    """).bind("p", project).mapValue(Long.class).one().block(TIMEOUT)).isZero();
            assertThat(db.sql("""
                    SELECT status='DISPATCHED' AND completed_at IS NULL AND base_prompt_version IS NULL
                    FROM persona_generation_jobs WHERE persona_set_id=:s
                    """).bind("s", set).mapValue(Boolean.class).one().block(TIMEOUT)).isTrue();
        } finally {
            db.sql("ALTER TABLE " + table + " DROP CONSTRAINT " + constraint).then().block(TIMEOUT);
        }
        callback(job, result, "test-persona-worker").expectStatus().isNoContent();
        assertProjectStatus("READY");
    }

    @Test
    @DisplayName("전송 전·이전 시도의 실패는 거절하고 같은 실패 재전송은 최초 결과를 보존한다")
    void recordsOnlyCurrentAttemptFailure() {
        long set = registerInitialSet();
        UUID job = db.sql("SELECT persona_generation_job_id FROM persona_generation_jobs WHERE persona_set_id=:s")
                .bind("s", set).mapValue(UUID.class).one().block(TIMEOUT);
        failure(job, 1, "MODEL_ERROR").expectStatus().isEqualTo(409);
        db.sql("UPDATE persona_generation_jobs SET attempt_no=2, dispatch_attempts=1 WHERE persona_set_id=:s")
                .bind("s", set).then().block(TIMEOUT);
        failure(job, 1, "MODEL_ERROR").expectStatus().isEqualTo(409);
        assertProjectStatus("PROCESSING");
        failure(job, 2, "MODEL_ERROR").expectStatus().isNoContent();
        var stored = db.sql("SELECT status::text, error_code, completed_at FROM persona_generation_jobs WHERE persona_set_id=:s")
                .bind("s", set).fetch().one();
        var first = stored.block(TIMEOUT);
        assertThat(first).containsEntry("status", "FAILED").containsEntry("error_code", "MODEL_ERROR");
        failure(job, 2, "MODEL_ERROR").expectStatus().isNoContent();
        assertThat(stored.block(TIMEOUT)).isEqualTo(first);
        failure(job, 2, "OTHER_ERROR").expectStatus().isEqualTo(409);
        assertUnpublished();
        assertProjectStatus("FAILED");
    }

    @ParameterizedTest(name = "{index}. 추가 위원 작업 {0}")
    @ValueSource(strings = {"성공", "실패"})
    @DisplayName("후속 위원 작업 결과는 기존 공개 구성과 프로젝트 준비 상태를 유지한다")
    void customResultKeepsReadyProject(String outcome) {
        long initial = registerInitialSet();
        var original = db.sql("SELECT persona_id FROM persona_set_members WHERE persona_set_id=:s ORDER BY display_order")
                .bind("s", initial).mapValue(Long.class).all()
                .map(id -> new Member(id, "기존 프롬프트 " + id, questions("기존 질문 " + id)))
                .collectList().block(TIMEOUT);
        callback(markPersonaJobSent(initial),
                new PersonaGenerationResult(1, "SUCCEEDED", "v1", original, null), "test-persona-worker")
                .expectStatus().isNoContent();
        var draft = new PersonaDraft("추가 위원", position, field(0), specialty, gender, affinity);
        long custom = service.addMember(project, owner, initial, draft).block(TIMEOUT).setId();
        UUID job = markPersonaJobSent(custom);

        if (outcome.equals("성공")) {
            long target = db.sql("""
                    SELECT p.persona_id FROM persona_set_members m JOIN personas p USING (persona_id)
                    WHERE m.persona_set_id=:s AND p.prompt IS NULL
                    """).bind("s", custom).mapValue(Long.class).one().block(TIMEOUT);
            var success = new PersonaGenerationResult(1, "SUCCEEDED", "v1",
                    List.of(new Member(target, "새 위원 프롬프트", questions("추가 위원 질문"))), null);
            callback(job, success, "test-persona-worker").expectStatus().isNoContent();
            assertThat(jobStatus(custom)).isEqualTo("SUCCEEDED");
        } else {
            failure(job, 1, "MODEL_ERROR").expectStatus().isNoContent();
            assertThat(db.sql("SELECT type FROM user_notifications WHERE project_id=:p AND payload->>'personaSetId'=CAST(:s AS text)")
                    .bind("p", project).bind("s", custom).mapValue(String.class).all().collectList().block(TIMEOUT))
                    .isEmpty();
            assertThat(jobStatus(custom)).isEqualTo("FAILED");
        }
        assertProjectStatus("READY");
        get(project, owner).expectStatus().isOk().expectBody()
                .jsonPath("$.data.personaSetId").isEqualTo(Long.toString(initial));
    }

    @Test
    @DisplayName("같은 프로젝트 위원을 저장한 뒤 다른 프로젝트 위원이 섞이면 구성 전체를 롤백한다")
    void rollsBackMixedProjectMembers() {
        long other = createProject(owner);
        // 마지막 위원만 타 프로젝트 소속으로 저장되게 해 실제 등록 트랜잭션의 롤백을 확인한다.
        String hook = "test_foreign_persona_" + project;
        db.sql("""
                CREATE FUNCTION %s() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN
                    NEW.project_id := %d;
                    RETURN NEW;
                END; $$
                """.formatted(hook, other)).then().block(TIMEOUT);
        try {
            db.sql("""
                    CREATE TRIGGER %s BEFORE INSERT ON personas FOR EACH ROW
                    WHEN (NEW.project_id = %d AND NEW.name = '위원4') EXECUTE FUNCTION %s()
                    """.formatted(hook, project, hook)).then().block(TIMEOUT);
            assertThatThrownBy(this::registerInitialSet).isInstanceOf(IllegalStateException.class)
                    .hasMessageContaining("프로젝트가 일치");
            assertCounts(0, 0, 0, 0);
            assertUnpublished();
            assertThat(db.sql("SELECT count(*) FROM personas WHERE project_id=:other")
                    .bind("other", other).mapValue(Long.class).one().block(TIMEOUT)).isZero();
        } finally {
            db.sql("DROP TRIGGER IF EXISTS " + hook + " ON personas").then().block(TIMEOUT);
            db.sql("DROP FUNCTION " + hook + "()").then().block(TIMEOUT);
        }
    }

    @Test
    @DisplayName("동일 구성의 정순·역순 동시 등록은 구성 하나와 대기 작업 하나로 수렴한다")
    void concurrentReplayCreatesOnePendingSet() {
        var ids = Mono.zip(service.registerInitialSet(project, drafts), service.registerInitialSet(project, drafts.reversed())).block(TIMEOUT);
        assertThat(ids.getT1()).isEqualTo(ids.getT2());
        long set = ids.getT1();
        assertCounts(5, 1, 5, 1);
        assertThat(db.sql("""
                SELECT count(*) FROM persona_set_members m JOIN personas p USING (persona_id)
                WHERE m.persona_set_id=:s AND p.project_id=:p
                """).bind("s", set).bind("p", project).mapValue(Long.class).one().block(TIMEOUT)).isEqualTo(5L);
        assertThat(db.sql("SELECT status::text FROM persona_generation_jobs WHERE persona_set_id=:s")
                .bind("s", set).mapValue(String.class).one().block(TIMEOUT)).isEqualTo("PENDING");
        assertUnpublished();
    }

    @ParameterizedTest
    @ValueSource(strings = {"타 프로젝트 세부분야", "다른 분야 세부분야", "없는 직책", "없는 성별", "없는 우호도", "없는 분야", "중복 분야"})
    @DisplayName("잘못된 선택이 포함된 다섯 명은 구성·구성원·작업을 남기지 않는다")
    void rollsBackInvalidSelection(String invalid) {
        Long detail = switch (invalid) {
            case "타 프로젝트 세부분야" -> specialty(createProject(owner), field(4));
            case "다른 분야 세부분야" -> specialty;
            default -> null;
        };
        long selectedField = switch (invalid) {
            case "없는 분야" -> Long.MAX_VALUE;
            case "중복 분야" -> field(1);
            default -> field(4);
        };
        drafts.set(4, new PersonaDraft("위원4", invalid.equals("없는 직책") ? Long.MAX_VALUE : position,
                selectedField, detail, invalid.equals("없는 성별") ? Long.MAX_VALUE : gender,
                invalid.equals("없는 우호도") ? Long.MAX_VALUE : affinity));
        assertThatThrownBy(() -> registerInitialSet()).isInstanceOfSatisfying(ResponseStatusException.class,
                e -> assertThat(e.getStatusCode().value()).isEqualTo(400));
        assertCounts(0, 0, 0, 0);
        assertUnpublished();
    }

    @Test
    @DisplayName("입력이 달라진 재등록은 409이며 원래 구성은 동일 ID로 재사용한다")
    void rejectsChangedReplay() {
        long original = registerInitialSet();
        var changed = new ArrayList<>(drafts);
        changed.set(1, new PersonaDraft("다른 위원", position, field(1), null, gender, affinity));
        assertRegisterConflict(changed);
        assertThat(registerInitialSet()).isEqualTo(original);
        assertCounts(5, 1, 5, 1);
    }

    @Test
    @DisplayName("입력값이 같아도 기존 구성원이 다른 프로젝트 소속이면 재등록을 거절한다")
    void rejectsMalformedReplay() {
        registerInitialSet();
        moveMemberToForeignProject();
        assertRegisterConflict(drafts);
        assertCounts(4, 1, 5, 1);
    }

    @Test
    @DisplayName("공개 전 소유자는 409, 미인증은 401, 타인·삭제 프로젝트는 404를 받는다")
    void restrictsUnpublishedReads() {
        client.get().uri(PATH, project).exchange().expectStatus().isUnauthorized();
        get(project, owner).expectStatus().isEqualTo(409);
        registerInitialSet();
        get(project, owner).expectStatus().isEqualTo(409);
        get(project, createUser()).expectStatus().isNotFound();
        db.sql("UPDATE projects SET deleted_at=now() WHERE id=:p").bind("p", project).then().block(TIMEOUT);
        get(project, owner).expectStatus().isNotFound();
    }

    @Test
    @DisplayName("공개된 다섯 위원을 표시 순서로 조회하고 선택지 정보만 제공한다")
    void returnsPublishedMembersInDisplayOrder() {
        long set = registerInitialSet();
        publish(set);
        // PK·입력 순서와 다른 유효한 표시 순서를 만든다.
        db.sql("UPDATE persona_set_members SET display_order=display_order+100 WHERE persona_set_id=:s")
                .bind("s", set).then().block(TIMEOUT);
        db.sql("""
                WITH ordered AS (
                    SELECT persona_id, row_number() OVER (ORDER BY persona_id DESC)-1 AS ord
                    FROM persona_set_members WHERE persona_set_id=:s
                )
                UPDATE persona_set_members m SET display_order=ordered.ord FROM ordered
                WHERE m.persona_set_id=:s AND m.persona_id=ordered.persona_id
                """).bind("s", set).then().block(TIMEOUT);
        var expected = db.sql("""
                SELECT p.persona_id, p.name, m.display_order FROM persona_set_members m JOIN personas p USING (persona_id)
                WHERE m.persona_set_id=:s ORDER BY m.display_order
                """).bind("s", set).fetch().all().collectList().block(TIMEOUT);
        var body = get(project, owner).expectStatus().isOk().expectBody().returnResult().getResponseBody();
        var data = mapper.readTree(body).path("data");
        assertStringId(data.path("personaSetId"), set);
        var people = data.path("personas");
        assertThat(people.isArray()).isTrue();
        assertThat(people.size()).isEqualTo(5);
        for (int i = 0; i < people.size(); i++) {
            var person = people.get(i);
            var row = expected.get(i);
            String name = row.get("name").toString();
            int index = Integer.parseInt(name.substring("위원".length()));
            assertStringId(person.path("personaId"), (Long) row.get("persona_id"));
            assertThat(person.path("name").asString()).isEqualTo(name);
            assertThat(person.path("displayOrder").asInt()).isEqualTo((Integer) row.get("display_order"));
            assertThat(person.has("prompt")).isFalse();
            assertOption(person.path("position"), position, code, "직책");
            assertOption(person.path("field"), field(index), fields.get(index).get("code").toString(),
                    fields.get(index).get("name").toString());
            assertOption(person.path("gender"), gender, code, "성별");
            assertOption(person.path("affinity"), affinity, code, "우호도");
            if (index == 0) {
                assertOption(person.path("specialty"), specialty, null, "세부분야");
            } else {
                assertThat(person.path("specialty").isNull()).isTrue();
            }
        }
    }

    @ParameterizedTest
    @ValueSource(strings = {"", "   ", "\t", "\n", " \t\r\n "})
    @DisplayName("위원 한 명의 프롬프트가 비거나 공백 문자뿐이면 구성 전체 조회가 409를 반환한다")
    void rejectsBlankMemberPrompt(String prompt) {
        publish(registerInitialSet());
        db.sql("UPDATE personas SET prompt=:prompt WHERE project_id=:p AND name='위원1'")
                .bind("prompt", prompt).bind("p", project).then().block(TIMEOUT);
        get(project, owner).expectStatus().isEqualTo(409).expectBody().jsonPath("$.data").isEmpty();
    }

    @ParameterizedTest
    @ValueSource(strings = {"타 프로젝트 구성원", "타 프로젝트 구성 포인터", "미완료 작업"})
    @DisplayName("공개 구성이 오염되면 위원 정보를 일부라도 반환하지 않고 409를 반환한다")
    void rejectsCorruptPublication(String corruption) {
        long set = registerInitialSet();
        publish(set);
        long requested = project;
        if (corruption.equals("타 프로젝트 구성원")) {
            moveMemberToForeignProject();
        } else if (corruption.equals("미완료 작업")) {
            db.sql("UPDATE persona_generation_jobs SET status='DISPATCHED', completed_at=NULL WHERE persona_set_id=:s")
                    .bind("s", set).then().block(TIMEOUT);
        } else {
            requested = createProject(createUser());
            db.sql("UPDATE projects SET status='READY', initial_persona_set_id=:s WHERE id=:p")
                    .bind("s", set).bind("p", requested).then().block(TIMEOUT);
        }
        long requester = db.sql("SELECT user_id FROM projects WHERE id=:p").bind("p", requested)
                .mapValue(Long.class).one().block(TIMEOUT);
        get(requested, requester).expectStatus().isEqualTo(409).expectBody().jsonPath("$.data").isEmpty();
    }

    private void assertStringId(JsonNode node, long id) {
        assertThat(node.isString()).isTrue();
        assertThat(node.asString()).isEqualTo(Long.toString(id));
    }

    private void assertOption(JsonNode option, long id, String expectedCode, String name) {
        assertThat(option.propertyNames()).containsExactlyInAnyOrderElementsOf(
                expectedCode == null ? List.of("id", "name") : List.of("id", "code", "name"));
        assertStringId(option.path("id"), id);
        assertThat(option.path("name").asString()).isEqualTo(name);
        if (expectedCode != null) assertThat(option.path("code").asString()).isEqualTo(expectedCode);
    }

    private void assertRegisterConflict(List<PersonaDraft> input) {
        assertThatThrownBy(() -> service.registerInitialSet(project, input).block(TIMEOUT))
                .isInstanceOfSatisfying(ResponseStatusException.class, e -> assertThat(e.getStatusCode().value()).isEqualTo(409));
    }

    private void assertCounts(int people, int sets, int members, int jobs) {
        var counts = db.sql("""
                SELECT (SELECT count(*) FROM personas WHERE project_id=:p) AS people,
                       (SELECT count(*) FROM persona_sets WHERE project_id=:p) AS sets,
                       (SELECT count(*) FROM persona_set_members JOIN persona_sets USING (persona_set_id)
                        WHERE project_id=:p) AS members,
                       (SELECT count(*) FROM persona_generation_jobs JOIN persona_sets USING (persona_set_id)
                        WHERE project_id=:p) AS jobs
                """).bind("p", project).fetch().one().block(TIMEOUT);
        assertThat(counts).isEqualTo(Map.of("people", (long) people, "sets", (long) sets,
                "members", (long) members, "jobs", (long) jobs));
    }

    private void assertProjectStatus(String status) {
        client.get().uri(PROJECT_DETAIL, project).headers(h -> h.setBearerAuth(jwt.createAccessToken(owner, 0)))
                .exchange().expectStatus().isOk().expectBody().jsonPath("$.data.status").isEqualTo(status);
    }

    private void assertUnpublished() {
        assertThat(db.sql("SELECT initial_persona_set_id IS NULL FROM projects WHERE id=:p")
                .bind("p", project).mapValue(Boolean.class).one().block(TIMEOUT)).isTrue();
    }

    private void moveMemberToForeignProject() {
        long count = db.sql("UPDATE personas SET project_id=:other WHERE project_id=:p AND name='위원1'")
                .bind("other", createProject(createUser())).bind("p", project).fetch().rowsUpdated().block(TIMEOUT);
        assertThat(count).isEqualTo(1);
    }

    private void publish(long set) {
        db.sql("UPDATE personas SET prompt='\t내부 전용\n프롬프트\r\n' WHERE project_id=:p")
                .bind("p", project).then().block(TIMEOUT);
        db.sql("UPDATE persona_generation_jobs SET status='SUCCEEDED', completed_at=now() WHERE persona_set_id=:s")
                .bind("s", set).then().block(TIMEOUT);
        db.sql("UPDATE projects SET status='READY', initial_persona_set_id=:s WHERE id=:p")
                .bind("s", set).bind("p", project).then().block(TIMEOUT);
    }

    private long registerInitialSet() {
        return service.registerInitialSet(project, drafts).block(TIMEOUT);
    }

    private WebTestClient.ResponseSpec get(long id, long user) {
        return client.get().uri(PATH, id).headers(h -> h.setBearerAuth(jwt.createAccessToken(user, 0))).exchange();
    }

    private long field(int index) {
        return (Long) fields.get(index).get("persona_field_id");
    }

    private long specialty(long projectId, long fieldId) {
        return db.sql("""
                INSERT INTO project_persona_specialties(project_id,persona_field_id,name) VALUES (:p,:f,'세부분야')
                RETURNING project_persona_specialty_id
                """).bind("p", projectId).bind("f", fieldId).mapValue(Long.class).one().block(TIMEOUT);
    }

    private long lookup(String table, String key, String name) {
        return db.sql("INSERT INTO " + table + "(code,name) VALUES (:c,:n) RETURNING " + key)
                .bind("c", code).bind("n", name).mapValue(Long.class).one().block(TIMEOUT);
    }

    private long createUser() {
        return db.sql("INSERT INTO users(email,password,name) VALUES (:e,'unused','소유자') RETURNING id")
                .bind("e", UUID.randomUUID()+"@example.invalid").mapValue(Long.class).one().block(TIMEOUT);
    }

    private long createProject(long user) {
        return db.sql("INSERT INTO projects(user_id,title,status) VALUES (:u,:title,'PROCESSING') RETURNING id")
                .bind("u", user).bind("title", "테스트 " + UUID.randomUUID()).mapValue(Long.class).one().block(TIMEOUT);
    }
}
