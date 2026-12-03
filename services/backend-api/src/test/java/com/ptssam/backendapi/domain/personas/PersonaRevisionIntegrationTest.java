package com.ptssam.backendapi.domain.personas;

import com.ptssam.backendapi.domain.personas.dto.PersonaDraft;
import com.ptssam.backendapi.domain.personas.dto.SavePersonaSetRequest;
import com.ptssam.backendapi.domain.personas.dto.SavePersonaSetRequest.FieldDataSelection;
import com.ptssam.backendapi.domain.personas.repository.PersonaDispatchRepository;
import com.ptssam.backendapi.global.security.JwtService;
import com.ptssam.backendapi.support.TestHttp;
import io.r2dbc.spi.ConnectionFactory;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Nested;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.TestInstance;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.core.io.ClassPathResource;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.http.MediaType;
import org.springframework.r2dbc.connection.init.ResourceDatabasePopulator;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.context.TestPropertySource;
import org.springframework.test.web.reactive.server.WebTestClient;
import org.springframework.transaction.ReactiveTransactionManager;
import org.springframework.transaction.reactive.TransactionalOperator;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;
import reactor.core.publisher.Sinks;
import reactor.core.scheduler.Schedulers;
import tools.jackson.databind.ObjectMapper;
import tools.jackson.databind.node.ObjectNode;

import java.time.Duration;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.function.Supplier;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT)
@ActiveProfiles({"local", "test"})
@TestPropertySource(locations = "classpath:application-test.properties", properties = {
        "spring.sql.init.mode=never", "spring.r2dbc.pool.enabled=false", "aws.s3.enabled=false", "app.dev-seed.enabled=false",
        "app.document-jobs.dispatch.enabled=false", "app.persona-jobs.dispatch.enabled=false",
        "app.file-parsing.dispatch.enabled=false", "app.document-jobs.callback-token=persona-field-data-test"
})
@TestInstance(TestInstance.Lifecycle.PER_CLASS)
@DisplayName("[API] 프로젝트 위원 구성 수정 및 상태 조회")
class PersonaRevisionIntegrationTest {
    private static final String SCHEMA = "persona_revision_" + UUID.randomUUID().toString().replace("-", "");
    private static final Duration WAIT = Duration.ofSeconds(10);
    private static final String PATH = "/api/project/{project}/persona-sets/{set}/members/{persona}/revisions";
    private static final long PROJECT = 1;

    private static final String SERVICE_TOKEN = "persona-field-data-test";
    private static final String JOB_PATH = "/api/internal/persona-generation-jobs/";
    @Autowired DatabaseClient db;
    @Autowired PersonaDispatchRepository dispatcher;
    @Autowired ConnectionFactory factory;
    @Autowired ReactiveTransactionManager transactions;
    @Autowired JwtService jwt;
    @Autowired ObjectMapper mapper;
    @LocalServerPort int port;
    private WebTestClient http;
    private boolean schemaCreated;
    private long initial, source, target;
    private String ownerToken;
    private PersonaDraft changed;

    @DynamicPropertySource
    static void isolate(DynamicPropertyRegistry registry) {
        registry.add("spring.r2dbc.properties.schema", () -> SCHEMA);
    }

    private void createSchema() {
        assertThat(db.sql("SELECT current_database()").mapValue(String.class).one().block(WAIT)).isEqualTo("ptssam_test");
        exec("CREATE SCHEMA " + SCHEMA);
        schemaCreated = true;
        assertThat(db.sql("SELECT array_to_string(current_schemas(false), ',')").mapValue(String.class).one().block(WAIT))
                .isEqualTo(SCHEMA);
    }

    @AfterEach
    void removeSchema() {
        if (schemaCreated) {
            exec("DROP SCHEMA " + SCHEMA + " CASCADE");
            schemaCreated = false;
        }
    }

    @BeforeEach
    void seed() {
        createSchema();
        new ResourceDatabasePopulator(new ClassPathResource("schema.sql"),
                new ClassPathResource("db/local/session-seed.sql"), new ClassPathResource("fixtures/session-personas.sql"))
                .populate(factory).block(WAIT);
        http = TestHttp.client(port, WAIT);
        long owner = id("SELECT user_id FROM projects WHERE id=1");
        ownerToken = jwt.createAccessToken(owner, 0);
        initial = id("SELECT initial_persona_set_id FROM projects WHERE id=1");
        source = id("SELECT persona_set_id FROM persona_sets WHERE project_id=1 AND persona_set_id<>" + initial);
        // PK와 역순인 표시 순서 및 위원별로 구분되는 기존 생성 결과를 준비한다.
        exec("UPDATE persona_set_members SET display_order=display_order+10 WHERE persona_set_id=" + source);
        exec("UPDATE persona_set_members SET display_order=14-display_order WHERE persona_set_id=" + source);
        target = id("SELECT persona_id FROM persona_set_members WHERE display_order=2 AND persona_set_id=" + source);
        exec("UPDATE personas SET prompt='원본 프롬프트 ' || persona_id");
        exec("""
                INSERT INTO questions(persona_id,question_text)
                SELECT persona_id, '기존 질문 ' || persona_id || '-' || n FROM personas CROSS JOIN generate_series(1,2) n
                """);
        long session = id("""
                INSERT INTO sessions(project_id,user_id,persona_set_id,mode,status,started_at,ended_at)
                VALUES (1,%d,%d,'PRACTICE','ENDED',now()-interval '2 hours',now()-interval '1 hour') RETURNING id
                """.formatted(owner, source));
        exec("INSERT INTO session_personas(session_id,persona_id) SELECT " + session
                + ",persona_id FROM persona_set_members WHERE display_order IN (2,4) AND persona_set_id=" + source);
        long field = option("fields", "field");
        long specialty = id("INSERT INTO project_persona_specialties(project_id,persona_field_id,name) VALUES (1,"
                + field + ",'세부 전문 분야') RETURNING project_persona_specialty_id");
        changed = new PersonaDraft("새 위원", option("positions", "position"), field, specialty,
                option("genders", "gender"), option("affinities", "affinity"));
    }

    @Nested
    @DisplayName("위원 구성별 생성 상태 조회")
    class GenerationStatus {
        @ParameterizedTest(name = "커스텀 구성의 {0} 상태와 최초 구성의 상태를 구분한다")
        @ValueSource(strings = {"PENDING", "DISPATCHED", "SUCCEEDED", "FAILED"})
        void readsRequestedSetWithoutWriting(String status) {
            exec("UPDATE persona_sets SET revision_key=decode(repeat('ab',32),'hex') WHERE persona_set_id=" + source);
            String failure = "GENERATION_FAILED";
            db.sql("""
                    UPDATE persona_generation_jobs SET status=CAST(:state AS persona_generation_job_status),
                        completed_at=CASE WHEN :state IN ('SUCCEEDED','FAILED') THEN now() END,
                        error_code=CASE WHEN :state='FAILED' THEN :failure ELSE 'STALE_ERROR' END
                    WHERE persona_set_id=:s
                    """).bind("state", status).bind("failure", failure).bind("s", source).then().block(WAIT);
            var before = snapshot();
            assertStatus(initial, "SUCCEEDED", null);
            assertStatus(source, status, status.equals("FAILED") ? failure : null);
            assertThat(snapshot()).isEqualTo(before);
        }

        @Test
        @DisplayName("미인증은 401, 타인·다른 프로젝트 구성·없는 프로젝트나 구성은 404를 반환한다")
        void hidesInaccessibleSets() {
            long foreignSet = id("SELECT initial_persona_set_id FROM projects WHERE id=2");
            String otherToken = jwt.createAccessToken(id("SELECT user_id FROM projects WHERE id=2"), 0);
            long sameOwnerProject = id("""
                    INSERT INTO projects(user_id,title,status)
                    SELECT user_id,'같은 소유자의 별도 프로젝트','READY' FROM projects WHERE id=1 RETURNING id
                    """);
            var before = snapshot();
            getStatus(PROJECT, source, null).expectStatus().isUnauthorized();
            getStatus(PROJECT, source, otherToken).expectStatus().isNotFound();
            getStatus(PROJECT, foreignSet, ownerToken).expectStatus().isNotFound();
            getStatus(sameOwnerProject, source, ownerToken).expectStatus().isNotFound();
            getStatus(Long.MAX_VALUE, source, ownerToken).expectStatus().isNotFound();
            getStatus(PROJECT, Long.MAX_VALUE, ownerToken).expectStatus().isNotFound();
            assertThat(snapshot()).isEqualTo(before);
        }

        @Test
        @DisplayName("작업 없는 소유 구성은 409이고 타인 또는 삭제 프로젝트에는 404를 반환한다")
        void distinguishesMissingJobFromInaccessibleProject() {
            exec("DELETE FROM persona_generation_jobs WHERE persona_set_id=" + source);
            String otherToken = jwt.createAccessToken(id("SELECT user_id FROM projects WHERE id=2"), 0);
            var before = snapshot();
            getStatus(PROJECT, source, ownerToken).expectStatus().isEqualTo(409);
            getStatus(PROJECT, source, otherToken).expectStatus().isNotFound();
            assertThat(snapshot()).isEqualTo(before);
            exec("UPDATE projects SET deleted_at=now() WHERE id=1");
            var deleted = snapshot();
            getStatus(PROJECT, initial, ownerToken).expectStatus().isNotFound();
            getStatus(PROJECT, source, ownerToken).expectStatus().isNotFound();
            assertThat(snapshot()).isEqualTo(deleted);
        }

        private void assertStatus(long set, String expected, String errorCode) {
            var body = getStatus(PROJECT, set, ownerToken).expectStatus().isOk().expectBody().returnResult().getResponseBody();
            var data = mapper.readTree(body).path("data");
            assertThat(data.propertyNames()).containsExactlyInAnyOrder("personaSetId", "generationStatus", "errorCode",
                    "progressPercent", "trackingKey");
            assertThat(data.path("trackingKey").asString()).isNotBlank();
            if ("SUCCEEDED".equals(expected)) assertThat(data.path("progressPercent").asInt()).isEqualTo(100);
            else assertThat(data.path("progressPercent").isNull()).isTrue();
            assertThat(data.path("personaSetId").isString()).isTrue();
            assertThat(data.path("personaSetId").asString()).isEqualTo(Long.toString(set));
            assertThat(data.path("generationStatus").asString()).isEqualTo(expected);
            if (errorCode == null) assertThat(data.path("errorCode").isNull()).isTrue();
            else assertThat(data.path("errorCode").asString()).isEqualTo(errorCode);
        }

        private WebTestClient.ResponseSpec getStatus(long project, long set, String token) {
            var request = http.get().uri("/api/project/{projectId}/persona-sets/{personaSetId}/status", project, set);
            if (token != null) request.headers(h -> h.setBearerAuth(token));
            return request.exchange();
        }
    }

    @ParameterizedTest(name = "{0}의 위원 한 명만 새로 만들고 원본과 과거 회차를 보존한다")
    @ValueSource(strings = {"공개 최초 구성", "별도 완료 구성"})
    void changesOnlyOnePersona(String scenario) {
        long set = scenario.equals("공개 최초 구성") ? initial : source;
        var old = members(set);
        long previous = old.get(2).id();
        var before = snapshot();
        long revised = responseSet(post(PROJECT, set, previous, ownerToken, true, changed), 201);
        assertThat(revised).isNotEqualTo(set);
        assertThat(id("SELECT project_id FROM persona_sets WHERE persona_set_id=" + revised)).isEqualTo(PROJECT);
        var result = members(revised);
        assertThat(result).hasSize(old.size());
        long replacement = result.get(2).id();
        assertThat(old).extracting(Member::id).doesNotContain(replacement);
        for (int i = 0; i < old.size(); i++) {
            assertThat(result.get(i)).isEqualTo(new Member(i == 2 ? replacement : old.get(i).id(), old.get(i).order()));
        }
        assertThat(draft(replacement)).isEqualTo(changed);
        assertThat(id("SELECT count(*) FROM personas WHERE prompt IS NULL AND project_id=1 AND persona_id=" + replacement)).isOne();
        assertThat(id("SELECT count(*) FROM questions WHERE persona_id=" + replacement)).isZero();
        assertThat(id("SELECT count(*) FROM persona_generation_jobs WHERE status='PENDING' AND dispatch_attempts=0 "
                + "AND completed_at IS NULL AND persona_set_id=" + revised)).isOne();

        assertCreationDelta(before, old.size());
    }

    @Nested
    @DisplayName("위원 아바타만 변경")
    class AvatarRevision {
        @Test
        @DisplayName("과거 회차의 아바타를 보존하고 같은 위원·질문으로 새 회차를 생성한다")
        void reusesGeneratedContentAndPreservesHistory() {
            exec("UPDATE persona_set_members SET avatar_id='m1' WHERE persona_set_id=" + source);
            long previousSession = id("SELECT id FROM sessions WHERE persona_set_id=" + source);
            var before = snapshot();
            long revised = responseSet(changeAvatar("m2"), 201);
            assertThat(revised).isNotEqualTo(source);
            assertThat(members(revised)).isEqualTo(members(source));
            var after = snapshot();
            for (String table : List.of("personas", "questions", "persona_generation_jobs")) {
                assertThat(after.get(table)).as(table).isEqualTo(before.get(table));
            }
            assertThat(id("SELECT count(*) FROM persona_set_members WHERE persona_set_id=" + revised
                    + " AND avatar_id=CASE WHEN persona_id=" + target + " THEN 'm2' ELSE 'm1' END"))
                    .isEqualTo(members(source).size());
            assertThat(responseSet(changeAvatar("m2"), 200)).isEqualTo(revised);
            assertThat(snapshot()).isEqualTo(after);

            var created = send(http.post().uri("/api/sessions"), ownerToken, true,
                    Map.of("projectId", PROJECT, "personaSetId", revised, "participantPersonaIds", List.of(target)))
                    .expectStatus().isCreated().expectBody().returnResult().getResponseBody();
            long newSession = Long.parseLong(mapper.readTree(created).path("data").path("sessionId").asString());
            assertSessionAvatar(previousSession, source, "m1");
            assertSessionAvatar(newSession, revised, "m2");
        }

        @Test
        @DisplayName("등록되지 않은 아바타 키는 400이고 저장된 데이터는 그대로다")
        void rejectsUnknownAvatar() {
            var before = snapshot();
            assertInvalidOption(changeAvatar("unknown-avatar"));
            changeAvatar(" ").expectStatus().isBadRequest().expectBody().jsonPath("$.data").isEmpty();
            assertThat(snapshot()).isEqualTo(before);
        }

        private WebTestClient.ResponseSpec changeAvatar(String avatar) {
            return send(http.post().uri("/api/project/{project}/persona-sets/{set}/members/{persona}/avatar",
                    PROJECT, source, target), ownerToken, true, Map.of("avatarId", avatar));
        }

        private void assertSessionAvatar(long session, long set, String avatar) {
            var body = http.get().uri("/api/project/{project}/sessions/{session}/personas", PROJECT, session)
                    .headers(h -> h.setBearerAuth(ownerToken)).exchange().expectStatus().isOk()
                    .expectBody().returnResult().getResponseBody();
            var data = mapper.readTree(body).path("data");
            assertThat(data.path("personaSetId").asString()).isEqualTo(Long.toString(set));
            var matching = data.path("personas").valueStream()
                    .filter(member -> member.path("personaId").asString().equals(Long.toString(target))).toList();
            assertThat(matching).singleElement().satisfies(member ->
                    assertThat(member.path("avatarId").asString()).isEqualTo(avatar));
        }
    }

    @Nested
    @DisplayName("위원 구성에 새 위원 추가")
    class AddMember {
        @Test
        @DisplayName("아홉 명 구성의 빈 순서를 유지하고 마지막 순서 다음에 열 번째 위원을 추가한다")
        void appendsAfterHighestOrder() {
            extendSource(4);
            var old = members(source);
            assertThat(old).hasSize(9);
            assertThat(old.getLast().order()).isGreaterThan(old.size());
            var before = snapshot();
            long result = responseSet(add(source, ownerToken), 201);
            assertAppended(result, old);
            assertCreationDelta(before, 10);
        }

        @Test
        @DisplayName("생성이 완료된 열 명 구성에 열한 번째 위원을 추가하면 409이고 저장된 행은 그대로다")
        void rejectsEleventhMember() {
            extendSource(5);
            assertThat(members(source)).hasSize(10);
            rejectAdd(source, ownerToken, 409);
        }

        @Test
        @DisplayName("열 명 구성에서 한 명을 교체하면 원본과 나머지 아홉 명의 ID·표시 순서를 보존한다")
        void revisesTenMemberSet() {
            extendSource(5);
            var original = members(source);
            assertThat(original).hasSize(10);
            long result = responseSet(post(PROJECT, source, target, ownerToken, true, changed), 201);
            assertThat(members(source)).isEqualTo(original);
            var revised = members(result);
            var previous = original.stream().filter(member -> member.id() == target).findFirst().orElseThrow();
            assertThat(revised).hasSize(10);
            var replacement = revised.stream().filter(member -> member.order() == previous.order())
                    .findFirst().orElseThrow();
            assertThat(original).extracting(Member::id).doesNotContain(replacement.id());
            assertThat(draft(replacement.id())).isEqualTo(changed);
            assertThat(revised).filteredOn(member -> member.order() != previous.order())
                    .containsExactlyElementsOf(original.stream().filter(member -> member.id() != target).toList());
        }

        @Test
        @DisplayName("동시 추가는 같은 ID로 수렴하고 같은 입력의 위원 수정은 별도 키를 사용한다")
        void concurrentAddsAreIndependentOfEdit() {
            var old = members(source);
            var before = snapshot();
            var replies = contend(db.sql("SELECT id FROM projects WHERE id=:p FOR UPDATE")
                    .bind("p", PROJECT).mapValue(Long.class).one().then(), 2, Mono.empty(), () -> add(source, ownerToken));
            assertThat(replies).extracting(Reply::status).containsExactlyInAnyOrder(201, 200);
            long added = replies.getFirst().setId();
            assertThat(replies.getLast().setId()).isEqualTo(added);
            assertAppended(added, old);
            assertCreationDelta(before, old.size() + 1);

            long edited = responseSet(post(PROJECT, source, target, ownerToken, true, changed), 201);
            assertThat(edited).isNotEqualTo(added);
            assertThat(revisionKey(edited)).isNotEqualTo(revisionKey(added));
            assertThat(members(edited)).hasSize(old.size());
            var saved = snapshot();
            assertThat(responseSet(add(source, ownerToken), 200)).isEqualTo(added);
            assertThat(responseSet(post(PROJECT, source, target, ownerToken, true, changed), 200)).isEqualTo(edited);
            assertThat(snapshot()).isEqualTo(saved);
        }

        @Test
        @DisplayName("미인증·타인·다른 프로젝트의 구성·삭제된 프로젝트에는 위원을 추가할 수 없다")
        void requiresOwnership() {
            rejectAdd(source, null, 401);
            rejectAdd(source, jwt.createAccessToken(id("SELECT user_id FROM projects WHERE id=2"), 0), 404);
            rejectAdd(id("SELECT initial_persona_set_id FROM projects WHERE id=2"), ownerToken, 404);
            exec("UPDATE projects SET deleted_at=now() WHERE id=1");
            rejectAdd(source, ownerToken, 404);
        }

        @ParameterizedTest(name = "비활성 {0} 선택 시 400이고 저장된 행은 그대로다")
        @ValueSource(strings = {"직책", "분야", "세부분야", "성별", "우호도"})
        void rejectsInactiveOption(String choice) {
            disableChoice(choice);
            var before = snapshot();
            assertInvalidOption(add(source, ownerToken));
            assertThat(snapshot()).isEqualTo(before);
        }

        @ParameterizedTest(name = "{0} 상태에서는 409이고 추가 구성이나 작업을 만들지 않는다")
        @ValueSource(strings = {"최초 구성 미공개", "원본 작업 대기", "원본 위원 질문 누락"})
        void rejectsUnreadySource(String condition) {
            switch (condition) {
                case "최초 구성 미공개" -> exec("UPDATE projects SET initial_persona_set_id=NULL WHERE id=1");
                case "원본 작업 대기" -> exec("UPDATE persona_generation_jobs SET status='PENDING', completed_at=NULL WHERE persona_set_id=" + source);
                case "원본 위원 질문 누락" -> exec("DELETE FROM questions WHERE persona_id=" + target);
                default -> throw new AssertionError(condition);
            }
            rejectAdd(source, ownerToken, 409);
        }

        private void extendSource(int extra) {
            var ready = members(initial);
            for (int i = 0; i < extra; i++) {
                db.sql("INSERT INTO persona_set_members(persona_set_id,persona_id,display_order) VALUES (:s,:id,:ord)")
                        .bind("s", source).bind("id", ready.get(i).id()).bind("ord", 9 + i * 2).then().block(WAIT);
            }
        }

        private void assertAppended(long result, List<Member> old) {
            assertThat(result).isNotEqualTo(source);
            assertThat(id("SELECT project_id FROM persona_sets WHERE persona_set_id=" + result)).isEqualTo(PROJECT);
            var roster = members(result);
            assertThat(roster).hasSize(old.size() + 1);
            assertThat(roster.subList(0, old.size())).isEqualTo(old);
            var last = roster.getLast();
            assertThat(last.order()).isEqualTo(old.getLast().order() + 1);
            assertThat(old).extracting(Member::id).doesNotContain(last.id());
            assertThat(draft(last.id())).isEqualTo(changed);
            assertThat(id("SELECT count(*) FROM personas WHERE project_id=1 AND prompt IS NULL AND persona_id=" + last.id())).isOne();
            assertThat(id("SELECT count(*) FROM questions WHERE persona_id=" + last.id())).isZero();
            assertThat(id("SELECT count(*) FROM persona_generation_jobs WHERE status='PENDING' AND dispatch_attempts=0 "
                    + "AND completed_at IS NULL AND persona_set_id=" + result)).isOne();
        }

        private WebTestClient.ResponseSpec add(long set, String token) {
            return send(http.post().uri("/api/project/{project}/persona-sets/{set}/members", PROJECT, set),
                    token, true, changed);
        }

        private void rejectAdd(long set, String token, int status) {
            var before = snapshot();
            add(set, token).expectStatus().isEqualTo(status);
            assertThat(snapshot()).isEqualTo(before);
        }
    }

    private void assertCreationDelta(Map<String, List<String>> before, int rosterSize) {
        var after = snapshot();
        var additions = Map.of("persona_sets", 1, "personas", 1, "persona_set_members", rosterSize,
                "persona_generation_jobs", 1);
        for (String table : before.keySet()) {
            if ("persona_specialties".equals(table)) {
                assertThat(after.get(table)).as("기존 행 보존: %s", table).containsAll(before.get(table));
                continue;
            }
            assertThat(after.get(table)).as("기존 행 보존 및 정확한 증가량: %s", table)
                    .containsAll(before.get(table)).hasSize(before.get(table).size() + additions.getOrDefault(table, 0));
        }
    }

    @Test
    @DisplayName("동일한 입력이면 원본 구성 ID를 200으로 반환하고 아무 행도 바꾸지 않는다")
    void identicalDraftDoesNotWrite() {
        var before = snapshot();
        assertThat(responseSet(post(PROJECT, source, target, ownerToken, true, draft(target)), 200)).isEqualTo(source);
        assertThat(snapshot()).isEqualTo(before);
    }

    @Test
    @DisplayName("기존과 같은 내용으로 수정해도 비활성 선택지가 있으면 오류 코드를 반환한다")
    void rejectsInactiveOptionWhenDraftMatches() {
        var unchanged = draft(target);
        exec("UPDATE persona_positions SET is_active=false WHERE persona_position_id=" + unchanged.positionId());
        var before = snapshot();
        assertInvalidOption(post(PROJECT, source, target, ownerToken, true, unchanged));
        assertThat(snapshot()).isEqualTo(before);
    }

    @ParameterizedTest(name = "{0} 선택지가 비활성이면 변경 전체를 거절한다")
    @ValueSource(strings = {"직책", "분야", "세부분야", "성별", "우호도"})
    void rejectsInactiveChoice(String choice) {
        disableChoice(choice);
        var before = snapshot();
        assertInvalidOption(post(PROJECT, source, target, ownerToken, true, changed));
        assertThat(snapshot()).isEqualTo(before);
    }

    private void disableChoice(String choice) {
        String condition = switch (choice) {
            case "직책" -> "persona_positions SET is_active=false WHERE persona_position_id=" + changed.positionId();
            case "분야" -> "persona_fields SET is_active=false WHERE persona_field_id=" + changed.fieldId();
            case "세부분야" -> "project_persona_specialties SET is_active=false WHERE project_persona_specialty_id=" + changed.specialtyId();
            case "성별" -> "persona_genders SET is_active=false WHERE persona_gender_id=" + changed.genderId();
            case "우호도" -> "persona_affinities SET is_active=false WHERE persona_affinity_id=" + changed.affinityId();
            default -> throw new AssertionError(choice);
        };
        exec("UPDATE " + condition);
    }

    @Test
    @DisplayName("활성 세부분야라도 다른 프로젝트나 다른 분야 소속이면 저장하지 않는다")
    void rejectsMismatchedSpecialty() {
        long otherField = draft(target).fieldId();
        for (long specialty : List.of(
                id("INSERT INTO project_persona_specialties(project_id,persona_field_id,name) VALUES (2,"
                        + changed.fieldId() + ",'타 프로젝트') RETURNING project_persona_specialty_id"),
                id("INSERT INTO project_persona_specialties(project_id,persona_field_id,name) VALUES (1,"
                        + otherField + ",'타 분야') RETURNING project_persona_specialty_id"))) {
            reject(PROJECT, source, target, ownerToken, true, new PersonaDraft(changed.name(), changed.positionId(),
                    changed.fieldId(), specialty, changed.genderId(), changed.affinityId()), 400);
        }
    }

    @Test
    @DisplayName("공백 이름과 존재하지 않는 선택지는 400이며 구성과 생성 작업을 남기지 않는다")
    void rejectsInvalidDraft() {
        reject(PROJECT, source, target, ownerToken, true, new PersonaDraft("   ", changed.positionId(),
                changed.fieldId(), changed.specialtyId(), changed.genderId(), changed.affinityId()), 400);
        reject(PROJECT, source, target, ownerToken, true, new PersonaDraft(changed.name(), Long.MAX_VALUE,
                changed.fieldId(), changed.specialtyId(), changed.genderId(), changed.affinityId()), 400);
    }

    @Test
    @DisplayName("미인증·CSRF 누락·타인·삭제 프로젝트는 쓰기 없이 거절한다")
    void requiresAuthenticatedOwnerAndCsrf() {
        reject(PROJECT, source, target, null, true, changed, 401);
        reject(PROJECT, source, target, ownerToken, false, changed, 403);
        reject(PROJECT, source, target, jwt.createAccessToken(id("SELECT user_id FROM projects WHERE id=2"), 0),
                true, changed, 404);
        exec("UPDATE projects SET deleted_at=now() WHERE id=1");
        reject(PROJECT, source, target, ownerToken, true, changed, 404);
    }

    @Test
    @DisplayName("탈퇴한 소유자의 기존 JWT로는 저장할 수 없다")
    void rejectsDeletedOwner() {
        exec("UPDATE users SET deleted_at=now() WHERE id=(SELECT user_id FROM projects WHERE id=1)");
        reject(PROJECT, source, target, ownerToken, true, changed, 401);
    }

    @Test
    @DisplayName("없는 프로젝트·구성·위원 및 원본 구성에 속하지 않은 위원은 404를 반환한다")
    void hidesMissingAndOutOfScopeTargets() {
        long foreign = id("SELECT initial_persona_set_id FROM projects WHERE id=2");
        long outsider = members(foreign).getFirst().id();
        reject(Long.MAX_VALUE, source, target, ownerToken, true, changed, 404);
        reject(PROJECT, Long.MAX_VALUE, target, ownerToken, true, changed, 404);
        reject(PROJECT, foreign, outsider, ownerToken, true, changed, 404);
        reject(PROJECT, source, Long.MAX_VALUE, ownerToken, true, changed, 404);
        reject(PROJECT, source, members(initial).getFirst().id(), ownerToken, true, changed, 404);
        reject(PROJECT, source, outsider, ownerToken, true, changed, 404);
        exec("UPDATE personas SET project_id=2 WHERE persona_id=" + target);
        reject(PROJECT, source, target, ownerToken, true, changed, 404);
    }

    @ParameterizedTest(name = "{0}인 원본은 변경할 수 없다")
    @ValueSource(strings = {"최초 구성 미공개", "최초 작업 미완료", "작업 없음", "PENDING", "DISPATCHED", "FAILED",
            "프롬프트 누락", "질문 누락", "타 프로젝트 위원이 섞인 구성"})
    void rejectsUnavailableSource(String scenario) {
        switch (scenario) {
            case "최초 구성 미공개" -> exec("UPDATE projects SET initial_persona_set_id=NULL WHERE id=1");
            case "최초 작업 미완료" -> exec("UPDATE persona_generation_jobs SET status='DISPATCHED', completed_at=NULL WHERE persona_set_id=" + initial);
            case "작업 없음" -> exec("DELETE FROM persona_generation_jobs WHERE persona_set_id=" + source);
            case "프롬프트 누락" -> exec("UPDATE personas SET prompt=NULL WHERE persona_id=" + members(source).getFirst().id());
            case "질문 누락" -> exec("DELETE FROM questions WHERE persona_id=" + members(source).getFirst().id());
            case "타 프로젝트 위원이 섞인 구성" -> exec("UPDATE personas SET project_id=2 WHERE persona_id=" + members(source).getFirst().id());
            default -> db.sql("""
                    UPDATE persona_generation_jobs SET status=CAST(:status AS persona_generation_job_status),
                      completed_at=CASE WHEN :status='FAILED' THEN now() END WHERE persona_set_id=:s
                    """).bind("status", scenario).bind("s", source).then().block(WAIT);
        }
        reject(PROJECT, source, target, ownerToken, true, changed, 409);
    }

    @Test
    @DisplayName("동일 요청 두 건은 프로젝트 잠금에서 경합해 201·200과 같은 구성 ID를 받고 이후에도 재사용한다")
    void concurrentRevisionAndReplay() {
        var before = snapshot();
        var roster = members(source);
        var requests = contend(db.sql("SELECT id FROM projects WHERE id=:p FOR UPDATE")
                .bind("p", PROJECT).mapValue(Long.class).one().then(), 2);
        assertThat(requests).extracting(Reply::status).containsExactlyInAnyOrder(201, 200);
        long first = requests.getFirst().setId();
        assertThat(requests.getLast().setId()).isEqualTo(first);
        assertThat(first).isNotEqualTo(source);
        long firstReplacement = members(first).get(2).id();
        assertThat(draft(firstReplacement)).isEqualTo(changed);
        assertThat(id("SELECT count(*) FROM persona_generation_jobs WHERE status='PENDING' AND persona_set_id=" + first)).isOne();
        assertCreationDelta(before, roster.size());

        var otherDraft = new PersonaDraft("별도 변경", changed.positionId(), changed.fieldId(),
                changed.specialtyId(), changed.genderId(), changed.affinityId());
        var afterFirst = snapshot();
        long second = responseSet(post(PROJECT, source, target, ownerToken, true, otherDraft), 201);
        assertThat(second).isNotIn(first, source);
        long secondReplacement = members(second).get(2).id();
        assertThat(secondReplacement).isNotEqualTo(firstReplacement);
        assertThat(draft(secondReplacement)).isEqualTo(otherDraft);
        assertThat(id("SELECT count(*) FROM persona_generation_jobs WHERE status='PENDING' AND persona_set_id=" + second)).isOne();
        assertCreationDelta(afterFirst, roster.size());
        assertThat(revisionKey(first)).isNotEqualTo(revisionKey(second));

        exec("UPDATE persona_positions SET is_active=false WHERE persona_position_id=" + changed.positionId());
        var disabled = snapshot();
        // 숫자 문자열로 보내도 역직렬화된 변경 내용은 최초 요청과 같다.
        var equivalent = Map.of("name", changed.name(), "positionId", Long.toString(changed.positionId()),
                "fieldId", Long.toString(changed.fieldId()), "specialtyId", changed.specialtyId().toString(),
                "genderId", Long.toString(changed.genderId()), "affinityId", Long.toString(changed.affinityId()));
        assertThat(responseSet(post(PROJECT, source, target, ownerToken, true, equivalent), 200)).isEqualTo(first);
        assertThat(responseSet(post(PROJECT, source, target, ownerToken, true, otherDraft), 200)).isEqualTo(second);
        assertThat(snapshot()).isEqualTo(disabled);
    }

    @Test
    @DisplayName("같은 입력에서도 원본 구성이나 대상 위원 하나만 달라지면 독립된 수정 키를 저장한다")
    void revisionKeyIncludesSourceAndTarget() {
        long otherSource = id("INSERT INTO persona_sets(project_id) VALUES (1) RETURNING persona_set_id");
        exec("""
                INSERT INTO persona_set_members(persona_set_id,persona_id,display_order)
                SELECT %d,persona_id,display_order FROM persona_set_members WHERE persona_set_id=%d
                """.formatted(otherSource, source));
        exec("INSERT INTO persona_generation_jobs(persona_set_id,status,completed_at) VALUES ("
                + otherSource + ",'SUCCEEDED',now())");
        long otherTarget = members(source).getFirst().id();
        assertThat(otherTarget).isNotEqualTo(target);
        long original = responseSet(post(PROJECT, source, target, ownerToken, true, changed), 201);
        long bySource = responseSet(post(PROJECT, otherSource, target, ownerToken, true, changed), 201);
        long byTarget = responseSet(post(PROJECT, source, otherTarget, ownerToken, true, changed), 201);
        assertThat(List.of(original, bySource, byTarget)).doesNotHaveDuplicates();
        assertThat(List.of(revisionKey(original), revisionKey(bySource), revisionKey(byTarget))).doesNotHaveDuplicates();

        var beforeReplay = snapshot();
        assertThat(responseSet(post(PROJECT, otherSource, target, ownerToken, true, changed), 200)).isEqualTo(bySource);
        assertThat(responseSet(post(PROJECT, source, otherTarget, ownerToken, true, changed), 200)).isEqualTo(byTarget);
        assertThat(responseSet(post(PROJECT, source, target, ownerToken, true, changed), 200)).isEqualTo(original);
        assertThat(snapshot()).isEqualTo(beforeReplay);
    }

    @Test
    @DisplayName("최초 구성들의 NULL 키는 공존하고 다른 프로젝트에서도 같은 수정 키의 직접 삽입은 실패한다")
    void databaseEnforcesUniqueNonNullRevisionKey() {
        assertThat(id("""
                SELECT count(*) FROM projects p JOIN persona_sets s ON s.persona_set_id=p.initial_persona_set_id
                WHERE p.id IN (1,2) AND s.revision_key IS NULL
                """)).isEqualTo(2);
        long revised = responseSet(post(PROJECT, source, target, ownerToken, true, changed), 201);
        revisionKey(revised);
        var before = snapshot();
        assertThatThrownBy(() -> db.sql("""
                INSERT INTO persona_sets(project_id,revision_key)
                SELECT 2,revision_key FROM persona_sets WHERE persona_set_id=:s
                """).bind("s", revised).then().block(WAIT)).isInstanceOf(DuplicateKeyException.class);
        assertThat(snapshot()).isEqualTo(before);
    }

    @ParameterizedTest(name = "세부분야 {0}인 기존 수정 키로 재전송하면 저장된 구성 ID를 반환한다")
    @ValueSource(strings = {"선택", "미선택"})
    @DisplayName("위원 추가 도입 전 저장한 수정 요청을 재전송할 수 있다")
    void replaysPreAddMemberRevisionKey(String specialtyChoice) {
        Long specialty = specialtyChoice.equals("선택") ? changed.specialtyId() : null;
        var draft = new PersonaDraft("기존 수정 위원", changed.positionId(), changed.fieldId(),
                specialty, changed.genderId(), changed.affinityId());
        long result = responseSet(post(PROJECT, source, target, ownerToken, true, draft), 201);

        // 1156e06의 해시 입력 순서·타입을 고정해 구버전에서 커밋된 결과 행을 재현한다.
        // 현재 revisionKey()를 사용하면 계산 방식이 바뀌어도 회귀를 발견할 수 없다.
        var legacy = db.sql("""
                UPDATE persona_sets SET revision_key = pg_catalog.sha256(convert_to(
                    CAST(jsonb_build_array(CAST(:src AS bigint), CAST(:target AS bigint), CAST(:name AS text),
                         CAST(:position AS bigint), CAST(:field AS bigint), CAST(:specialty AS bigint),
                         CAST(:gender AS bigint), CAST(:affinity AS bigint)) AS text), 'UTF8'))
                WHERE persona_set_id = :result
                """).bind("src", source).bind("target", target).bind("name", draft.name())
                .bind("position", draft.positionId()).bind("field", draft.fieldId())
                .bind("gender", draft.genderId()).bind("affinity", draft.affinityId()).bind("result", result);
        legacy = specialty == null ? legacy.bindNull("specialty", Long.class) : legacy.bind("specialty", specialty);
        assertThat(legacy.fetch().rowsUpdated().block(WAIT)).isOne();

        var saved = snapshot();
        assertThat(responseSet(post(PROJECT, source, target, ownerToken, true, draft), 200)).isEqualTo(result);
        assertThat(snapshot()).isEqualTo(saved);
    }

    private String revisionKey(long set) {
        String key = db.sql("SELECT encode(revision_key,'hex') FROM persona_sets WHERE persona_set_id=:s AND revision_key IS NOT NULL")
                .bind("s", set).mapValue(String.class).one().block(WAIT);
        assertThat(key).as("수정 구성 %d의 키", set).isNotEmpty();
        return key;
    }

    @Test
    @DisplayName("변경 이후 원본에 미완성 위원이 추가되어도 같은 요청은 기존 결과를 쓰기 없이 반환한다")
    void replaysAfterSourceGainsIncompleteMember() {
        long result = responseSet(post(PROJECT, source, target, ownerToken, true, changed), 201);
        var savedMembers = members(result);
        long incomplete = insertIncompletePersona();
        exec("INSERT INTO persona_set_members(persona_set_id,persona_id,display_order) VALUES ("
                + source + "," + incomplete + ",5)");
        assertThat(members(source)).hasSize(6).contains(new Member(incomplete, 5));
        var beforeReplay = snapshot();
        assertThat(responseSet(post(PROJECT, source, target, ownerToken, true, changed), 200)).isEqualTo(result);
        assertThat(members(result)).hasSize(5).isEqualTo(savedMembers);
        assertThat(snapshot()).isEqualTo(beforeReplay);
    }

    @ParameterizedTest(name = "여섯 번째 위원을 {0} 위원으로 교체하면 커밋된 구성 전체를 기준으로 판정한다")
    @ValueSource(strings = {"준비된", "미완성"})
    void observesInPlaceMemberReplacement(String readiness) {
        boolean ready = readiness.equals("준비된");
        var firstFive = members(source);
        var otherMembers = members(initial);
        long sixth = otherMembers.getFirst().id();
        long replacement = ready ? otherMembers.get(1).id() : insertIncompletePersona();
        exec("INSERT INTO persona_set_members(persona_set_id,persona_id,display_order) VALUES ("
                + source + "," + sixth + ",5)");
        assertThat(members(source)).hasSize(6).endsWith(new Member(sixth, 5));
        var before = snapshot();

        // 부모 구성은 잠그지 않는다. HTTP 조회가 자식 행에서 대기할 때 같은 행의 위원 ID만 교체한다.
        var lock = db.sql("""
                SELECT persona_id FROM persona_set_members WHERE persona_set_id=:s AND display_order=5 FOR UPDATE
                """).bind("s", source).mapValue(Long.class).one().doOnNext(id -> assertThat(id).isEqualTo(sixth)).then();
        var replace = db.sql("""
                UPDATE persona_set_members SET persona_id=:newId WHERE persona_set_id=:s AND persona_id=:oldId
                """).bind("newId", replacement).bind("s", source).bind("oldId", sixth).fetch().rowsUpdated()
                .doOnNext(n -> assertThat(n).isOne()).then();
        var reply = contend(lock, 1, replace).getFirst();
        var committed = members(source);
        assertThat(committed).hasSize(6).endsWith(new Member(replacement, 5));
        assertThat(committed.subList(0, 5)).isEqualTo(firstFive);
        if (!ready) {
            assertThat(reply.status()).isEqualTo(409);
            // 요청으로 생긴 행은 없어야 한다. 변경된 원본 구성원 행은 위에서 별도로 검증했다.
            var after = snapshot();
            assertThat(after.get("persona_set_members")).hasSameSizeAs(before.get("persona_set_members"));
            after.remove("persona_set_members");
            before.remove("persona_set_members");
            assertThat(after).isEqualTo(before);
            return;
        }
        assertThat(reply.status()).isEqualTo(201);
        assertThat(reply.setId()).isNotEqualTo(source);
        var copied = members(reply.setId());
        assertThat(copied).hasSize(committed.size());
        for (int i = 0; i < committed.size(); i++) {
            var original = committed.get(i);
            if (original.id() == target) {
                assertThat(copied.get(i).order()).isEqualTo(original.order());
                assertThat(copied.get(i).id()).isNotEqualTo(target);
                assertThat(draft(copied.get(i).id())).isEqualTo(changed);
            } else {
                assertThat(copied.get(i)).isEqualTo(original);
            }
        }
    }

    @Nested
    @DisplayName("최종 심사위원 명단 일괄 저장")
    class BulkSave {
        @Test
        @DisplayName("유지·수정·제외·추가를 순서대로 저장하고 기존 질문과 회차를 보존한다")
        void replacesRosterWithoutChangingHistory() {
            var originals = members(source);
            setSourceAvatar(originals.get(0).id(), "m1");
            setSourceAvatar(originals.get(1).id(), "m2");
            var before = snapshot();

            ObjectNode body = mapper.valueToTree(new SavePersonaSetRequest(source, changes()));
            var unchanged = (ObjectNode) body.path("members").get(0);
            var edited = (ObjectNode) body.path("members").get(1);
            unchanged.putNull("avatarId");
            edited.remove("avatarId");
            long saved = responseSet(save(body), 201);

            var roster = members(saved);
            assertThat(roster).hasSize(5).extracting(Member::order).containsExactly(0, 1, 2, 3, 4);
            assertThat(roster).extracting(Member::id).containsExactly(
                    originals.get(0).id(), roster.get(1).id(), roster.get(2).id(),
                    originals.get(3).id(), originals.get(4).id());
            assertThat(roster).extracting(Member::id).doesNotContain(originals.get(1).id(), originals.get(2).id());
            assertThat(roster.get(1).id()).isNotEqualTo(roster.get(2).id());
            assertThat(draft(roster.get(1).id())).isEqualTo(changed);
            assertThat(draft(roster.get(2).id())).isEqualTo(newDraft());
            assertThat(avatar(saved, roster.get(0).id())).isEqualTo("m1");
            assertThat(avatar(saved, roster.get(1).id())).isEqualTo("m2");
            assertThat(avatar(saved, roster.get(2).id())).isEqualTo("f3");
            assertThat(id("""
                    SELECT count(*) FROM persona_set_members m JOIN personas p USING (persona_id)
                    WHERE m.persona_set_id=%d AND p.prompt IS NULL
                    """.formatted(saved))).isEqualTo(2);
            assertThat(id("SELECT count(*) FROM persona_generation_jobs WHERE status='PENDING' "
                    + "AND dispatch_attempts=0 AND persona_set_id=" + saved)).isOne();
            assertThat(members(source)).isEqualTo(originals);
            var after = snapshot();
            assertThat(after.get("personas")).containsAll(before.get("personas"));
            assertThat(after.get("questions")).isEqualTo(before.get("questions"));
            assertThat(after.get("sessions")).isEqualTo(before.get("sessions"));
            assertThat(after.get("session_personas")).isEqualTo(before.get("session_personas"));
            assertThat(after.get("projects")).isEqualTo(before.get("projects"));
            http.get().uri("/api/project/{project}/persona-sets/{set}/status", PROJECT, saved)
                    .headers(h -> h.setBearerAuth(ownerToken)).exchange().expectStatus().isOk()
                    .expectBody().jsonPath("$.data.generationStatus").isEqualTo("PENDING");
            send(http.post().uri("/api/sessions"), ownerToken, true, Map.of("projectId", PROJECT, "personaSetId", saved))
                    .expectStatus().isEqualTo(409);
        }

        @Test
        @DisplayName("아바타·순서·제외만 바꾼 구성은 질문을 재사용해 즉시 세션을 생성한다")
        void reusesReadyQuestions() {
            long excluded = members(initial).getFirst().id();
            exec("INSERT INTO persona_set_members(persona_set_id,persona_id,display_order) VALUES ("
                    + source + "," + excluded + ",8)");
            var kept = members(source).subList(0, 5).reversed();
            var requests = new ArrayList<>(kept.stream().map(m -> retain(m.id())).toList());
            requests.set(0, new SavePersonaSetRequest.Member(kept.getFirst().id(), null, "f3"));
            var before = snapshot();

            long saved = responseSet(save(source, requests), 201);

            assertThat(members(saved)).extracting(Member::id).containsExactlyElementsOf(kept.stream().map(Member::id).toList());
            assertThat(id("SELECT generation_source_set_id FROM persona_sets WHERE persona_set_id=" + saved)).isEqualTo(source);
            assertThat(id("SELECT count(*) FROM persona_set_members WHERE avatar_id='f3' AND persona_set_id=" + saved)).isOne();
            assertThat(id("SELECT count(*) FROM persona_set_members WHERE avatar_id IS NOT NULL AND persona_set_id=" + source)).isZero();
            var after = snapshot();
            assertThat(after.get("persona_generation_jobs")).isEqualTo(before.get("persona_generation_jobs"));
            assertThat(after.get("personas")).isEqualTo(before.get("personas"));
            assertThat(after.get("questions")).isEqualTo(before.get("questions"));

            http.get().uri("/api/project/{project}/persona-sets/{set}/status", PROJECT, saved)
                    .headers(h -> h.setBearerAuth(ownerToken)).exchange().expectStatus().isOk()
                    .expectBody().jsonPath("$.data.generationStatus").isEqualTo("SUCCEEDED");
            var response = send(http.post().uri("/api/sessions"), ownerToken, true,
                    Map.of("projectId", PROJECT, "personaSetId", saved))
                    .expectStatus().isCreated().expectBody().returnResult().getResponseBody();
            long sessionId = Long.parseLong(mapper.readTree(response).path("data").path("sessionId").asString());
            assertThat(id("SELECT persona_set_id FROM sessions WHERE id=" + sessionId)).isEqualTo(saved);
            var participants = db.sql("""
                    SELECT persona_id FROM session_personas
                    WHERE session_id=:session
                    """).bind("session", sessionId).mapValue(Long.class).all().collectList().block(WAIT);
            assertThat(participants).containsExactlyInAnyOrderElementsOf(kept.stream().map(Member::id).toList());
        }

        @Test
        @DisplayName("명단과 속성이 같으면 기존 구성 ID를 반환한다")
        void unchangedRosterReturnsOriginal() {
            var requests = retained();
            var first = requests.getFirst().personaId();
            requests.set(0, new SavePersonaSetRequest.Member(first, draft(first), null));
            var before = snapshot();
            assertThat(responseSet(save(source, requests), 200)).isEqualTo(source);
            assertThat(snapshot()).isEqualTo(before);
        }

        @Test
        @DisplayName("기존 선택지가 비활성화되어도 유지 위원의 설정을 명시하거나 생략한 요청은 같은 구성으로 저장한다")
        void retainsInactiveChoicesInEquivalentRequests() {
            var retainedOnly = changes();
            long retainedId = retainedOnly.getFirst().personaId();
            var original = draft(retainedId);
            exec("UPDATE persona_positions SET is_active=false WHERE persona_position_id=" + original.positionId());
            var withDraft = new ArrayList<>(retainedOnly);
            withDraft.set(0, new SavePersonaSetRequest.Member(retainedId, original, null));

            // 같은 비활성 선택지를 새 구성원 설정에 사용하면 저장할 수 없다.
            var withInvalidNewDraft = new ArrayList<>(withDraft);
            withInvalidNewDraft.set(2, new SavePersonaSetRequest.Member(null, original, null));
            var before = snapshot();
            assertInvalidOption(save(source, withInvalidNewDraft));
            assertThat(snapshot()).isEqualTo(before);

            long saved = responseSet(save(source, withDraft), 201);
            assertThat(members(saved).getFirst().id()).isEqualTo(retainedId);
            assertThat(draft(retainedId)).isEqualTo(original);
            var after = snapshot();
            assertThat(after.get("persona_sets")).hasSize(before.get("persona_sets").size() + 1);
            assertThat(after.get("persona_generation_jobs")).hasSize(before.get("persona_generation_jobs").size() + 1);
            assertThat(responseSet(save(source, retainedOnly), 200)).isEqualTo(saved);
            assertThat(snapshot()).isEqualTo(after);
        }

        @ParameterizedTest(name = "{0} 요청이 동시에 와도 구성과 생성 작업을 한 건만 저장한다")
        @ValueSource(strings = {"동일한", "표현만 다른"})
        void concurrentRequestsCreateOneSet(String variant) {
            var body = changes();
            long retainedId = body.getFirst().personaId();
            setSourceAvatar(retainedId, "m1");
            var second = new ArrayList<>(body);
            if (variant.equals("표현만 다른")) {
                second.set(0, new SavePersonaSetRequest.Member(retainedId, draft(retainedId), "m1"));
                assertThat(second).isNotEqualTo(body);
            }
            var firstRequest = new AtomicBoolean(true);
            var lock = db.sql("SELECT id FROM projects WHERE id=1 FOR UPDATE").mapValue(Long.class).one().then();
            var before = snapshot();
            var results = contend(lock, 2, Mono.empty(), () -> save(source,
                    firstRequest.getAndSet(false) ? body : second));
            assertThat(results).extracting(Reply::status).containsExactlyInAnyOrder(200, 201);
            assertThat(results).extracting(Reply::setId).containsExactly(results.getFirst().setId(), results.getFirst().setId());
            var after = snapshot();
            assertThat(after.get("persona_sets")).hasSize(before.get("persona_sets").size() + 1);
            assertThat(after.get("persona_generation_jobs")).hasSize(before.get("persona_generation_jobs").size() + 1);
            assertThat(after.get("personas")).hasSize(before.get("personas").size() + 2);
        }

        @Test
        @DisplayName("마지막 생성 작업 INSERT에 실패하면 위원·구성·멤버 저장을 전부 롤백한다")
        void rollsBackAfterWritingRoster() {
            long maxSet = id("SELECT max(persona_set_id) FROM persona_sets");
            exec("ALTER TABLE persona_generation_jobs ADD CONSTRAINT reject_new_job CHECK (persona_set_id <= "
                    + maxSet + ")");
            var before = snapshot();

            save(source, changes()).expectStatus().is5xxServerError();

            assertThat(snapshot()).isEqualTo(before);
        }

        @Test
        @DisplayName("다른 프로젝트의 위원과 세부 분야를 거절하고 기존 데이터를 보존한다")
        void rejectsForeignReferences() {
            var before = snapshot();
            long otherSet = id("SELECT initial_persona_set_id FROM projects WHERE id=2");
            var requests = retained();
            requests.set(0, retain(members(otherSet).getFirst().id()));
            save(source, requests).expectStatus().isNotFound();
            save(otherSet, retained()).expectStatus().isNotFound();

            long otherSpecialty = id("INSERT INTO project_persona_specialties(project_id,persona_field_id,name) VALUES (2,"
                    + changed.fieldId() + ",'다른 프로젝트 세부 분야') RETURNING project_persona_specialty_id");
            assertThat(snapshot().get("persona_sets")).isEqualTo(before.get("persona_sets"));
            var foreignDraft = new PersonaDraft(changed.name(), changed.positionId(), changed.fieldId(), otherSpecialty,
                    changed.genderId(), changed.affinityId());
            requests = retained();
            requests.set(0, new SavePersonaSetRequest.Member(requests.getFirst().personaId(), foreignDraft, null));
            before = snapshot();
            assertInvalidOption(save(source, requests));
            assertThat(snapshot()).isEqualTo(before);
        }

        @Test
        @DisplayName("명단 4명·11명과 중복 위원은 거절하고 10명까지 저장한다")
        void enforcesRosterSizeAndUniqueExistingIds() {
            var requests = retained();
            var before = snapshot();
            save(source, requests.subList(0, 4)).expectStatus().isBadRequest();
            requests.set(1, requests.getFirst());
            save(source, requests).expectStatus().isBadRequest();
            requests = retained();
            for (int i = 0; i < 6; i++) {
                var draft = new PersonaDraft("신규 위원 " + i, changed.positionId(), changed.fieldId(),
                        changed.specialtyId(), changed.genderId(), changed.affinityId());
                requests.add(new SavePersonaSetRequest.Member(null, draft, null));
            }
            save(source, requests).expectStatus().isBadRequest();
            assertThat(snapshot()).isEqualTo(before);
            assertThat(members(responseSet(save(source, requests.subList(0, 10)), 201))).hasSize(10);
        }

        @Test
        @DisplayName("자료가 바뀐 위원 한 명만 생성하며 준비된 자료 A와 연결 없는 기존 위원을 다시 쓴다")
        void reusesQuestionVariants() {
            long original = members(source).getFirst().id();
            PersonaDraft settings = draft(original);
            long dataA = fieldData("자료 A", settings.fieldId(), "분야가 같은 질문 A", true);
            long dataB = fieldData("자료 B", settings.fieldId(), "분야가 같은 질문 B", true);
            long otherField = id("SELECT persona_field_id FROM persona_fields WHERE persona_field_id <> " + settings.fieldId() + " LIMIT 1");
            addFieldQuestion(dataA, otherField, "다른 분야 질문");
            assertReadiness(settings, dataA, false);
            assertReadiness(settings, null, true);

            long setA = responseSet(save(source, withData(source, dataA)), 201);
            long variantA = members(setA).getFirst().id();
            assertThat(variantA).isNotEqualTo(original);
            assertThat(members(setA).subList(1, 5)).isEqualTo(members(source).subList(1, 5));
            send(http.post().uri("/api/sessions"), ownerToken, true,
                    Map.of("projectId", PROJECT, "personaSetId", setA)).expectStatus().isEqualTo(409);
            assertReadiness(settings, dataA, false);

            exec("INSERT INTO project_document_jobs(project_id,status,files) VALUES (1,'SUCCEEDED','[]')");
            finishGeneration(setA, variantA, dataA, "분야가 같은 질문 A");
            assertReadiness(settings, dataA, true);
            long answerA = id("SELECT id FROM questions WHERE persona_id=" + variantA);
            http.get().uri("/api/project/1/persona-sets/" + setA).headers(h -> h.setBearerAuth(ownerToken))
                    .exchange().expectStatus().isOk().expectBody()
                    .jsonPath("$.data.personas[0].personaId").isEqualTo(Long.toString(variantA))
                    .jsonPath("$.data.personas[0].fieldDataId").isEqualTo(Long.toString(dataA))
                    .jsonPath("$.data.personas[0].fieldDataTitle").isEqualTo("자료 A");

            long setB = responseSet(save(setA, withData(setA, dataB)), 201);
            long variantB = members(setB).getFirst().id();
            assertThat(variantB).isNotIn(original, variantA);
            finishGeneration(setB, variantB, dataB, "분야가 같은 질문 B");
            long jobCount = id("SELECT count(*) FROM persona_generation_jobs");

            long restoredA = responseSet(save(setB, withData(setB, dataA)), 201);
            assertThat(members(restoredA).getFirst().id()).isEqualTo(variantA);
            assertThat(id("SELECT id FROM questions WHERE persona_id=" + variantA)).isEqualTo(answerA);
            long detached = responseSet(save(restoredA, withData(restoredA, null)), 201);
            assertThat(members(detached).getFirst().id()).isEqualTo(original);
            assertThat(id("SELECT count(*) FROM persona_generation_jobs")).isEqualTo(jobCount);

            byte[] session = send(http.post().uri("/api/sessions"), ownerToken, true, Map.of(
                            "projectId", PROJECT, "personaSetId", restoredA, "mode", "PRACTICE",
                            "participantPersonaIds", List.of(variantA)))
                    .expectStatus().isCreated().expectBody().returnResult().getResponseBody();
            long sessionId = mapper.readTree(session).path("data").path("sessionId").asLong();
            assertThat(id("SELECT field_data_id FROM session_persona_field_data_links WHERE session_id=" + sessionId))
                    .isEqualTo(dataA);
            // 회차 중 priority가 0보다 큰 질문도 다음 회차 준비 질문에 섞이지 않는다.
            exec("UPDATE sessions SET status='IN_PROGRESS', started_at=now() WHERE id=" + sessionId);
            String questionsPath = "/api/internal/sessions/" + sessionId + "/questions";
            http.post().uri(questionsPath).headers(h -> h.setBearerAuth(SERVICE_TOKEN))
                    .bodyValue(Map.of("personaId", variantA, "text", "회차 중 질문", "priority", 1))
                    .exchange().expectStatus().isOk();
            http.get().uri(questionsPath).headers(h -> h.setBearerAuth(SERVICE_TOKEN))
                    .exchange().expectStatus().isOk().expectBody()
                    .jsonPath("$.data.length()").isEqualTo(1)
                    .jsonPath("$.data[0].questionId").isEqualTo(Long.toString(answerA));
            http.get().uri("/api/project/1/sessions/" + sessionId + "/personas").headers(h -> h.setBearerAuth(ownerToken))
                    .exchange().expectStatus().isOk().expectBody()
                    .jsonPath("$.data.personas[0].fieldDataId").isEqualTo(Long.toString(dataA));
        }

        @Test
        @DisplayName("현장 질문을 편집하면 이전 위원 질문은 재사용하지 않고 새 위원만 생성한다")
        void regeneratesAfterFieldQuestionsChange() {
            var settings = draft(members(source).getFirst().id());
            long dataId = fieldData("편집할 자료", settings.fieldId(), "처음 질문", true);
            long firstSet = responseSet(save(source, withData(source, dataId)), 201);
            long oldPersona = members(firstSet).getFirst().id();
            exec("INSERT INTO project_document_jobs(project_id,status,files) VALUES (1,'SUCCEEDED','[]')");
            finishGeneration(firstSet, oldPersona, dataId, "처음 질문");
            long oldQuestion = id("SELECT id FROM questions WHERE persona_id=" + oldPersona);
            var original = send(http.post().uri("/api/sessions"), ownerToken, true, Map.of(
                    "projectId", PROJECT, "personaSetId", firstSet, "participantPersonaIds", List.of(oldPersona)))
                    .expectStatus().isCreated().expectBody().returnResult();
            long originalSession = mapper.readTree(original.getResponseBody()).path("data").path("sessionId").asLong();

            long qaId = id("SELECT id FROM field_data_qa_items WHERE field_data_id=" + dataId);
            send(http.patch().uri("/api/field-data/" + dataId + "/qa/" + qaId), ownerToken, true,
                    Map.of("answer", "수정한 답변")).expectStatus().isOk();
            assertReadiness(settings, dataId, false);
            send(http.post().uri("/api/sessions"), ownerToken, true,
                    Map.of("projectId", PROJECT, "personaSetId", firstSet)).expectStatus().isEqualTo(409);

            long revised = responseSet(save(firstSet, withData(firstSet, dataId)), 201);
            long revisedPersona = members(revised).getFirst().id();
            assertThat(revisedPersona).isNotEqualTo(oldPersona);
            assertThat(responseSet(save(firstSet, withData(firstSet, dataId)), 200)).isEqualTo(revised);
            finishGeneration(revised, revisedPersona, dataId, "처음 질문");
            long version = id("SELECT question_version FROM field_data WHERE id=" + dataId);
            // 같은 PATCH를 공백만 다르게 재전송해도 새로 준비한 질문을 계속 쓸 수 있다.
            send(http.patch().uri("/api/field-data/" + dataId + "/qa/" + qaId), ownerToken, true,
                    Map.of("personaFieldId", settings.fieldId(), "answer", "  수정한 답변  "))
                    .expectStatus().isOk();
            assertThat(id("SELECT question_version FROM field_data WHERE id=" + dataId)).isEqualTo(version);
            assertReadiness(settings, dataId, true);
            send(http.post().uri("/api/sessions"), ownerToken, true,
                    Map.of("projectId", PROJECT, "personaSetId", revised)).expectStatus().isCreated();
            assertThat(id("SELECT id FROM questions WHERE persona_id=" + oldPersona)).isEqualTo(oldQuestion);
            assertThat(id("SELECT persona_set_id FROM sessions WHERE id=" + originalSession)).isEqualTo(firstSet);
        }

        @Test
        @DisplayName("복사할 위원의 자료가 바뀌면 개별 위원 추가·수정은 새 구성을 만들지 않는다")
        void rejectsIndividualChangesWhenCopiedMemberIsStale() {
            var original = members(source).getFirst();
            var settings = draft(original.id());
            long dataId = fieldData("편집한 현장자료", settings.fieldId(), "원래 질문", true);
            long set = responseSet(save(source, withData(source, dataId)), 201);
            long linked = members(set).getFirst().id();
            long other = members(set).get(1).id();
            exec("INSERT INTO project_document_jobs(project_id,status,files) VALUES (1,'SUCCEEDED','[]')");
            finishGeneration(set, linked, dataId, "원래 질문");

            // 먼저 같은 개별 추가가 성공해도, 자료가 바뀐 뒤 이전 결과 ID를 다시 반환하면 안 된다.
            var add = http.post().uri("/api/project/" + PROJECT + "/persona-sets/" + set + "/members");
            responseSet(send(add, ownerToken, true, newDraft()), 201);
            long qaId = id("SELECT id FROM field_data_qa_items WHERE field_data_id=" + dataId);
            send(http.patch().uri("/api/field-data/" + dataId + "/qa/" + qaId), ownerToken, true,
                    Map.of("answer", "바뀐 답변")).expectStatus().isOk();
            var before = snapshot();

            send(http.post().uri("/api/project/" + PROJECT + "/persona-sets/" + set + "/members"),
                    ownerToken, true, newDraft()).expectStatus().isEqualTo(409)
                    .expectBody().jsonPath("$.message").value(message ->
                            assertThat(message.toString()).contains("심사위원 구성을 한 번에"));
            send(http.post().uri("/api/project/" + PROJECT + "/persona-sets/" + set + "/members"),
                    ownerToken, true, changed).expectStatus().isEqualTo(409);
            post(PROJECT, set, other, ownerToken, true, draft(other)).expectStatus().isEqualTo(409);
            post(PROJECT, set, Long.MAX_VALUE, ownerToken, true, draft(other)).expectStatus().isNotFound();
            assertThat(snapshot()).isEqualTo(before);

            // 자료를 연결한 위원 자체를 교체할 때는 최신 버전으로 다시 생성할 수 있다.
            long revised = responseSet(post(PROJECT, set, linked, ownerToken, true, settings), 201);
            assertThat(members(revised).getFirst().id()).isNotEqualTo(linked);
            assertThat(responseSet(post(PROJECT, set, linked, ownerToken, true, settings), 200)).isEqualTo(revised);
        }

        @Test
        @DisplayName("질문 생성 도중 자료를 바꾸면 이전 작업이 질문을 공개하지 않는다")
        void rejectsResultForChangedFieldData() {
            var settings = draft(members(source).getFirst().id());
            long dataId = fieldData("생성 도중 편집할 자료", settings.fieldId(), "생성 입력 질문", true);
            long set = responseSet(save(source, withData(source, dataId)), 201);
            long persona = members(set).getFirst().id();
            exec("INSERT INTO project_document_jobs(project_id,status,files) VALUES (1,'SUCCEEDED','[]')");
            var claim = dispatcher.claimDue(1, 4, Duration.ofSeconds(30), Duration.ofMinutes(2)).single().block(WAIT);
            long qaId = id("SELECT id FROM field_data_qa_items WHERE field_data_id=" + dataId);
            send(http.patch().uri("/api/field-data/" + dataId + "/qa/" + qaId), ownerToken, true,
                    Map.of("answer", "새 답변")).expectStatus().isOk();

            http.get().uri(JOB_PATH + claim.jobId() + "/field-data?attemptNo=" + claim.attemptNo() + "&personaId=" + persona)
                    .headers(h -> h.setBearerAuth(SERVICE_TOKEN)).exchange().expectStatus().isNotFound();
            var person = mapper.createObjectNode().put("personaId", persona).put("prompt", "이전 프롬프트")
                    .put("fieldDataId", Long.toString(dataId));
            person.putArray("questions").add("이전 질문");
            var result = mapper.createObjectNode().put("attemptNo", claim.attemptNo())
                    .put("status", "SUCCEEDED").put("basePromptVersion", "field-data-test");
            result.putArray("personas").add(person);
            for (int retry = 0; retry < 2; retry++) {
                http.post().uri(JOB_PATH + claim.jobId() + "/result").headers(h -> h.setBearerAuth(SERVICE_TOKEN))
                        .bodyValue(result).exchange().expectStatus().isNoContent();
            }
            assertThat(id("SELECT count(*) FROM questions WHERE persona_id=" + persona)).isZero();
            assertThat(id("SELECT count(*) FROM persona_generation_jobs WHERE persona_set_id=" + set
                    + " AND status='FAILED' AND error_code='FIELD_DATA_CHANGED'")).isOne();
            assertThat(responseSet(save(source, withData(source, dataId)), 201)).isNotEqualTo(set);
        }

        @Test
        @DisplayName("위원 연결 요청이 자료 편집 잠금을 기다린 뒤 삭제된 분야를 다시 검증한다")
        void rechecksCategoryAfterDataEditLock() {
            var settings = draft(members(source).getFirst().id());
            long dataId = fieldData("연결 경합 자료", settings.fieldId(), "삭제할 기술 질문", true);
            long otherField = id("SELECT persona_field_id FROM persona_fields WHERE is_active AND persona_field_id <> "
                    + settings.fieldId() + " LIMIT 1");
            addFieldQuestion(dataId, otherField, "남은 질문");
            var lock = db.sql("SELECT id FROM field_data WHERE id=:id FOR UPDATE")
                    .bind("id", dataId).mapValue(Long.class).one().then();
            var removeCategory = db.sql("DELETE FROM field_data_qa_items WHERE field_data_id=:id AND persona_field_id=:field")
                    .bind("id", dataId).bind("field", settings.fieldId()).then()
                    .then(db.sql("UPDATE field_data SET question_version=question_version+1 WHERE id=:id")
                            .bind("id", dataId).then());
            assertThat(contend(lock, 1, removeCategory, () -> save(source, withData(source, dataId))))
                    .extracting(Reply::status).containsExactly(400);
        }

        @Test
        @DisplayName("타인의 자료와 다른 분야 자료를 미리보기와 저장에서 거절한다")
        void rejectsIneligibleFieldData() {
            var settings = draft(members(source).getFirst().id());
            long otherField = id("SELECT persona_field_id FROM persona_fields WHERE persona_field_id <> " + settings.fieldId() + " LIMIT 1");
            long wrongField = fieldData("분야 불일치", otherField, "다른 분야", true);
            long foreign = fieldData("다른 소유자 자료", settings.fieldId(), "타인 Q&A", false);
            var before = snapshot();
            for (long dataId : List.of(wrongField, foreign)) {
                readiness(settings, dataId).expectStatus().isBadRequest();
                save(source, withData(source, dataId)).expectStatus().isBadRequest();
            }
            assertThat(snapshot()).isEqualTo(before);
        }

        @Test
        @DisplayName("V009 적용 전후 구버전이 저장한 회차 질문은 시작 질문과 준비 여부에서 제외한다")
        void excludesLegacyDynamicQuestionsAcrossMigration() {
            long previousSession = id("SELECT id FROM sessions WHERE persona_set_id=" + source);
            long withPrepared = target;
            long onlyDynamic = members(source).getLast().id();
            exec("DROP VIEW prepared_questions");
            exec("ALTER TABLE questions DROP COLUMN session_id");
            exec("ALTER TABLE personas DROP COLUMN field_data_id");
            exec("DELETE FROM questions WHERE persona_id=" + onlyDynamic);
            exec("UPDATE questions SET metadata=jsonb_build_object('kind','MAIN') WHERE persona_id=" + withPrepared);
            var preparedIds = db.sql("SELECT id FROM questions WHERE persona_id=:persona ORDER BY id")
                    .bind("persona", withPrepared).mapValue(Long.class).all().map(String::valueOf).collectList().block(WAIT);
            assertThat(preparedIds).hasSize(2);

            long followup = legacyQuestion(withPrepared, 4,
                    Map.of("kind", "FOLLOWUP", "sessionId", Long.toString(previousSession)));
            long interruption = legacyQuestion(onlyDynamic, 3, Map.of("kind", "INTERRUPTION"));
            long zeroPriority = legacyQuestion(onlyDynamic, 0, Map.of());
            long invalidSession = legacyQuestion(onlyDynamic, 2,
                    Map.of("kind", "FOLLOWUP", "sessionId", "999999999999999999999999"));
            long nonParticipant = legacyQuestion(members(source).getFirst().id(), 1,
                    Map.of("sessionId", previousSession));
            var migration = new ClassPathResource("db/migration/V009__configure_persona_field_data.sql");
            for (int i = 0; i < 2; i++) {
                new ResourceDatabasePopulator(migration).populate(factory).block(WAIT);
            }

            assertThat(id("SELECT count(*) FROM questions WHERE session_id IS NULL AND id IN (%d,%d,%d,%d,%d)"
                    .formatted(followup, interruption, zeroPriority, invalidSession, nonParticipant))).isEqualTo(5);
            assertThat(id("SELECT count(*) FROM prepared_questions WHERE id IN (%d,%d,%d,%d,%d)"
                    .formatted(followup, interruption, zeroPriority, invalidSession, nonParticipant))).isZero();

            byte[] created = send(http.post().uri("/api/sessions"), ownerToken, true, Map.of(
                            "projectId", PROJECT, "personaSetId", source, "mode", "PRACTICE",
                            "participantPersonaIds", List.of(withPrepared)))
                    .expectStatus().isCreated().expectBody().returnResult().getResponseBody();
            long sessionId = mapper.readTree(created).path("data").path("sessionId").asLong();
            exec("UPDATE sessions SET status='IN_PROGRESS', started_at=now() WHERE id=" + sessionId);

            var legacyMetadata = Map.of("sessionId", Long.toString(sessionId), "kind", "INTERRUPTION",
                    "questionRef", "legacy-dynamic-ref");
            long writtenAfterMigration = legacyQuestion(withPrepared, 2, legacyMetadata);
            legacyQuestion(onlyDynamic, 5, Map.of("origin", "DYNAMIC"));
            assertThat(id("SELECT count(*) FROM questions WHERE id=" + writtenAfterMigration + " AND session_id IS NULL"))
                    .isOne();

            String path = "/api/internal/sessions/" + sessionId + "/questions";
            http.get().uri(path).headers(h -> h.setBearerAuth(SERVICE_TOKEN)).exchange()
                    .expectStatus().isOk().expectBody().jsonPath("$.data[*].questionId").isEqualTo(preparedIds);
            http.post().uri(path).headers(h -> h.setBearerAuth(SERVICE_TOKEN))
                    .bodyValue(Map.of("personaId", withPrepared, "text", "동적 질문 재전송", "metadata", legacyMetadata))
                    .exchange().expectStatus().isOk().expectBody()
                    .jsonPath("$.data.questionId").isEqualTo(Long.toString(writtenAfterMigration));
            assertThat(id("SELECT count(*) FROM questions WHERE metadata->>'questionRef'='legacy-dynamic-ref'"))
                    .isOne();
            assertReadiness(draft(withPrepared), null, true);
            assertReadiness(draft(onlyDynamic), null, false);

            var backfill = new ClassPathResource("db/maintenance/backfill-session-question-ids.sql");
            for (int i = 0; i < 2; i++) {
                new ResourceDatabasePopulator(backfill).populate(factory).block(WAIT);
            }
            assertThat(id("SELECT session_id FROM questions WHERE id=" + followup)).isEqualTo(previousSession);
            assertThat(id("SELECT session_id FROM questions WHERE id=" + writtenAfterMigration)).isEqualTo(sessionId);
            assertThat(id("SELECT count(*) FROM questions WHERE session_id IS NULL AND id IN (%d,%d,%d,%d)"
                    .formatted(interruption, zeroPriority, invalidSession, nonParticipant))).isEqualTo(4);
            http.get().uri(path).headers(h -> h.setBearerAuth(SERVICE_TOKEN)).exchange()
                    .expectStatus().isOk().expectBody().jsonPath("$.data[*].questionId").isEqualTo(preparedIds);
        }

        @Test
        @DisplayName("회차 질문 백필을 실행할 때마다 최대 1,000건을 연결한다")
        void backfillsSessionQuestionsInBatches() {
            long sessionId = id("SELECT id FROM sessions WHERE persona_set_id=" + source);
            exec("""
                    INSERT INTO questions(persona_id, question_text, metadata)
                    SELECT %d, '기존 동적 질문 ' || n, jsonb_build_object('sessionId', '%d')
                    FROM generate_series(1, 1001) n
                    """.formatted(target, sessionId));

            var backfill = new ResourceDatabasePopulator(
                    new ClassPathResource("db/maintenance/backfill-session-question-ids.sql"));
            backfill.populate(factory).block(WAIT);
            assertThat(id("SELECT count(*) FROM questions WHERE session_id=" + sessionId)).isEqualTo(1000);
            backfill.populate(factory).block(WAIT);
            assertThat(id("SELECT count(*) FROM questions WHERE session_id=" + sessionId)).isEqualTo(1001);
        }

        private long legacyQuestion(long personaId, int priority, Map<String, ?> metadata) {
            return db.sql("""
                    INSERT INTO questions(persona_id, question_text, priority, metadata)
                    VALUES (:persona, '기존 동적 질문', :priority, CAST(:metadata AS jsonb))
                    RETURNING id
                    """).bind("persona", personaId).bind("priority", priority)
                    .bind("metadata", mapper.writeValueAsString(metadata)).mapValue(Long.class).one().block(WAIT);
        }

        private void assertReadiness(PersonaDraft draft, Long fieldDataId, boolean ready) {
            readiness(draft, fieldDataId).expectStatus().isOk().expectBody()
                    .jsonPath("$.data.ready").isEqualTo(ready);
        }

        private WebTestClient.ResponseSpec readiness(PersonaDraft draft, Long fieldDataId) {
            ObjectNode body = mapper.createObjectNode();
            body.set("draft", mapper.valueToTree(draft));
            if (fieldDataId != null) body.put("fieldDataId", Long.toString(fieldDataId));
            return send(http.post().uri("/api/project/1/persona-sets/question-readiness"), ownerToken, true, body);
        }

        private List<SavePersonaSetRequest.Member> withData(long setId, Long fieldDataId) {
            var rows = new ArrayList<>(members(setId).stream().map(m -> retain(m.id())).toList());
            rows.set(0, new SavePersonaSetRequest.Member(rows.getFirst().personaId(), null, null,
                    new FieldDataSelection(fieldDataId)));
            return rows;
        }

        private long fieldData(String title, long fieldId, String question, boolean owned) {
            long dataId = db.sql("""
                    INSERT INTO field_data(user_id,title) SELECT user_id, :title FROM projects WHERE id=:project RETURNING id
                    """).bind("title", title).bind("project", owned ? 1L : 2L).mapValue(Long.class).one().block(WAIT);
            addFieldQuestion(dataId, fieldId, question);
            return dataId;
        }

        private void addFieldQuestion(long dataId, long fieldId, String question) {
            db.sql("""
                    INSERT INTO field_data_qa_items(field_data_id,persona_field_id,question_text,answer_text,
                        source_type,embedding_model,embedding)
                    VALUES (:data,:field,:question,'현장 답변','REVIEW','BAAI/bge-m3',
                        CAST(array_fill(1::real, ARRAY[1024]) AS public.vector))
                    """).bind("data", dataId).bind("field", fieldId).bind("question", question).then().block(WAIT);
        }

        private void finishGeneration(long setId, long personaId, long fieldDataId, String question) {
            var claim = dispatcher.claimDue(1, 4, Duration.ofSeconds(30), Duration.ofMinutes(2)).single().block(WAIT);
            var payload = mapper.readTree(claim.body());
            assertThat(payload.path("personaSetId").asLong()).isEqualTo(setId);
            assertThat(payload.path("personas").size()).isOne();
            assertThat(payload.path("personas").get(0).path("fieldDataId").asString()).isEqualTo(Long.toString(fieldDataId));
            String selectedPath = JOB_PATH + claim.jobId() + "/field-data?attemptNo=";
            http.get().uri(selectedPath + claim.attemptNo() + "&personaId=" + personaId)
                    .exchange().expectStatus().isUnauthorized();
            http.get().uri(selectedPath + (claim.attemptNo() + 1) + "&personaId=" + personaId)
                    .headers(h -> h.setBearerAuth(SERVICE_TOKEN)).exchange().expectStatus().isNotFound();
            http.get().uri(selectedPath + claim.attemptNo() + "&personaId=" + personaId)
                    .headers(h -> h.setBearerAuth(SERVICE_TOKEN)).exchange().expectStatus().isOk().expectBody()
                    .jsonPath("$.data.fieldDataId").isEqualTo(Long.toString(fieldDataId))
                    .jsonPath("$.data.items.length()").isEqualTo(1)
                    .jsonPath("$.data.items[0].question").isEqualTo(question);
            var person = mapper.createObjectNode().put("personaId", personaId).put("prompt", "현장 Q&A를 참고한 프롬프트");
            person.putArray("questions").add("현장 Q&A를 참고한 준비 질문");
            var result = mapper.createObjectNode().put("attemptNo", claim.attemptNo())
                    .put("status", "SUCCEEDED").put("basePromptVersion", "field-data-test");
            result.putArray("personas").add(person);
            String resultPath = JOB_PATH + claim.jobId() + "/result";
            http.post().uri(resultPath).headers(h -> h.setBearerAuth(SERVICE_TOKEN)).bodyValue(result)
                    .exchange().expectStatus().isEqualTo(409);
            person.put("fieldDataId", Long.toString(fieldDataId));
            http.post().uri(resultPath).headers(h -> h.setBearerAuth(SERVICE_TOKEN)).bodyValue(result)
                    .exchange().expectStatus().isNoContent();
        }

        private ArrayList<SavePersonaSetRequest.Member> retained() {
            return new ArrayList<>(members(source).stream().map(m -> retain(m.id())).toList());
        }

        private List<SavePersonaSetRequest.Member> changes() {
            var requests = retained();
            requests.set(1, new SavePersonaSetRequest.Member(requests.get(1).personaId(), changed, null));
            requests.set(2, new SavePersonaSetRequest.Member(null, newDraft(), "f3"));
            return requests;
        }

        private PersonaDraft newDraft() {
            return new PersonaDraft("추가 위원", changed.positionId(), changed.fieldId(), changed.specialtyId(),
                    changed.genderId(), changed.affinityId());
        }

        private void setSourceAvatar(long personaId, String avatarId) {
            db.sql("UPDATE persona_set_members SET avatar_id=:avatar WHERE persona_set_id=:set AND persona_id=:id")
                    .bind("avatar", avatarId).bind("set", source).bind("id", personaId).then().block(WAIT);
        }

        private String avatar(long setId, long personaId) {
            return db.sql("SELECT avatar_id FROM persona_set_members WHERE persona_set_id=:set AND persona_id=:id")
                    .bind("set", setId).bind("id", personaId).mapValue(String.class).one().block(WAIT);
        }

        private SavePersonaSetRequest.Member retain(long personaId) {
            return new SavePersonaSetRequest.Member(personaId, null, null);
        }

        private WebTestClient.ResponseSpec save(long set, List<SavePersonaSetRequest.Member> roster) {
            return save(new SavePersonaSetRequest(set, roster));
        }

        private WebTestClient.ResponseSpec save(Object body) {
            return send(http.post().uri("/api/project/{project}/persona-sets", PROJECT), ownerToken, true, body);
        }
    }

    private long insertIncompletePersona() {
        return id("""
                INSERT INTO personas(project_id,name,persona_position_id,persona_field_id,persona_gender_id,persona_affinity_id)
                SELECT project_id,'미완성 위원',persona_position_id,persona_field_id,persona_gender_id,persona_affinity_id
                FROM personas WHERE persona_id=%d RETURNING persona_id
                """.formatted(target));
    }

    @Test
    @DisplayName("미커밋 구성원 삽입이 원본 구성 잠금을 막고 커밋 뒤에는 미완성 위원을 보고 409를 반환한다")
    void seesIncompleteMemberAfterForeignKeyLockReleases() {
        // 위원 자체는 먼저 커밋해 프로젝트 FK가 요청을 막지 않게 한다.
        long incomplete = insertIncompletePersona();
        var before = snapshot();
        var replies = contend(db.sql("""
                INSERT INTO persona_set_members(persona_set_id,persona_id,display_order) VALUES (:s,:id,5)
                """).bind("s", source).bind("id", incomplete).fetch().rowsUpdated()
                .doOnNext(n -> assertThat(n).isOne()).then(), 1);
        assertThat(replies).extracting(Reply::status).containsExactly(409);
        assertThat(members(source)).hasSize(6).contains(new Member(incomplete, 5));
        // 테스트 트랜잭션이 커밋한 한 행을 제외하고 모든 테이블의 기존 행을 대조한다.
        var after = snapshot();
        String inserted = db.sql("""
                SELECT to_jsonb(m)::text FROM persona_set_members m WHERE persona_set_id=:s AND persona_id=:id
                """).bind("s", source).bind("id", incomplete).mapValue(String.class).one().block(WAIT);
        assertThat(after.get("persona_set_members")).contains(inserted);
        after.put("persona_set_members", after.get("persona_set_members").stream().filter(row -> !row.equals(inserted)).toList());
        assertThat(after).isEqualTo(before);
    }

    private record Reply(int status, long setId) {}

    private List<Reply> contend(Mono<Void> lock, int requestCount) {
        return contend(lock, requestCount, Mono.empty());
    }

    private List<Reply> contend(Mono<Void> lock, int requestCount, Mono<Void> afterBlocked) {
        return contend(lock, requestCount, afterBlocked, () -> post(PROJECT, source, target, ownerToken, true, changed));
    }

    private List<Reply> contend(Mono<Void> lock, int requestCount, Mono<Void> afterBlocked,
                                Supplier<WebTestClient.ResponseSpec> request) {
        var holder = Sinks.<Integer>one();
        var release = Sinks.<Void>one();
        var holding = TransactionalOperator.create(transactions).transactional(lock.then(
                db.sql("SELECT pg_backend_pid()").mapValue(Integer.class).one()).flatMap(pid -> {
            holder.emitValue(pid, Sinks.EmitFailureHandler.FAIL_FAST);
            return release.asMono().then(afterBlocked).thenReturn(pid);
        }));
        var responses = holder.asMono().flatMapMany(pid -> Flux.range(0, requestCount)
                .flatMap(i -> Mono.fromCallable(() -> {
                    var result = request.get().expectBody().returnResult();
                    int status = result.getStatus().value();
                    if (status != 200 && status != 201) return new Reply(status, 0);
                    var value = mapper.readTree(result.getResponseBody()).path("data").path("personaSetId");
                    assertThat(value.isString()).isTrue();
                    return new Reply(status, Long.parseLong(value.asString()));
                }).subscribeOn(Schedulers.boundedElastic()), requestCount)).collectList();
        // 같은 행에 대기하는 두 번째 요청은 첫 대기자를 통해 간접 차단될 수도 있다.
        var observed = holder.asMono().flatMap(pid -> db.sql("""
                WITH RECURSIVE blocked(pid) AS (
                    SELECT CAST(:holder AS integer)
                    UNION
                    SELECT a.pid FROM blocked b JOIN pg_stat_activity a ON b.pid=ANY(pg_blocking_pids(a.pid))
                    WHERE a.datname=current_database() AND a.wait_event_type='Lock'
                )
                SELECT count(*)-1 FROM blocked
                """).bind("holder", pid).mapValue(Long.class).one()
                .filter(n -> n == requestCount).repeatWhenEmpty(attempts -> attempts).timeout(WAIT)
                .doOnNext(n -> release.emitEmpty(Sinks.EmitFailureHandler.FAIL_FAST)));
        return Mono.zip(holding, responses, observed)
                .doFinally(signal -> release.tryEmitEmpty()).block(WAIT.multipliedBy(2)).getT2();
    }

    private record Member(long id, int order) {}

    private List<Member> members(long set) {
        return db.sql("SELECT persona_id, display_order FROM persona_set_members WHERE persona_set_id=:s ORDER BY display_order")
                .bind("s", set).map((r, m) -> new Member(r.get("persona_id", Long.class), r.get("display_order", Integer.class)))
                .all().collectList().block(WAIT);
    }

    private PersonaDraft draft(long persona) {
        return db.sql("SELECT * FROM personas WHERE persona_id=:p").bind("p", persona)
                .map((r, m) -> new PersonaDraft(r.get("name", String.class), r.get("persona_position_id", Long.class),
                        r.get("persona_field_id", Long.class), r.get("project_persona_specialty_id", Long.class),
                        r.get("persona_gender_id", Long.class), r.get("persona_affinity_id", Long.class))).one().block(WAIT);
    }

    // 전체 행을 비교해 개수만으로는 드러나지 않는 프롬프트·질문·세션·참여자 변경도 검출한다.
    private Map<String, List<String>> snapshot() {
        var state = new LinkedHashMap<String, List<String>>();
        var tables = db.sql("SELECT quote_ident(tablename) FROM pg_tables WHERE schemaname=current_schema() ORDER BY tablename")
                .mapValue(String.class).all().collectList().block(WAIT);
        for (String table : tables) {
            state.put(table, db.sql("SELECT to_jsonb(t)::text FROM " + table + " t ORDER BY 1")
                    .mapValue(String.class).all().collectList().block(WAIT));
        }
        return state;
    }

    private WebTestClient.ResponseSpec post(long project, long set, long persona, String token, boolean csrf, Object body) {
        return send(http.post().uri(PATH, project, set, persona), token, csrf, body);
    }

    private WebTestClient.ResponseSpec send(WebTestClient.RequestBodySpec request, String token, boolean csrf, Object body) {
        request.contentType(MediaType.APPLICATION_JSON);
        if (token != null) request.headers(h -> h.setBearerAuth(token));
        if (csrf) {
            var response = http.get().uri("/api/user/csrf").exchange().expectStatus().isOk().expectBody().returnResult();
            var data = mapper.readTree(response.getResponseBody()).path("data");
            request.cookie("XSRF-TOKEN", response.getResponseCookies().getFirst("XSRF-TOKEN").getValue())
                    .header(data.path("headerName").asString(), data.path("token").asString());
        }
        return request.bodyValue(body).exchange();
    }

    private long responseSet(WebTestClient.ResponseSpec response, int status) {
        var body = response.expectStatus().isEqualTo(status).expectBody().returnResult().getResponseBody();
        var value = mapper.readTree(body).path("data").path("personaSetId");
        assertThat(value.isString()).isTrue();
        return Long.parseLong(value.asString());
    }

    private void assertInvalidOption(WebTestClient.ResponseSpec response) {
        response.expectStatus().isBadRequest().expectBody()
                .jsonPath("$.data.errorCode").isEqualTo("PERSONA_OPTION_INVALID");
    }

    private void reject(long project, long set, long persona, String token, boolean csrf, PersonaDraft body, int status) {
        var before = snapshot();
        post(project, set, persona, token, csrf, body).expectStatus().isEqualTo(status);
        assertThat(snapshot()).isEqualTo(before);
    }

    private long option(String table, String key) {
        return id("INSERT INTO persona_" + table + "(code,name) VALUES ('REVISION','새 선택') RETURNING persona_" + key + "_id");
    }

    private long id(String sql) { return db.sql(sql).mapValue(Long.class).one().block(WAIT); }
    private void exec(String sql) { db.sql(sql).then().block(WAIT); }
}
