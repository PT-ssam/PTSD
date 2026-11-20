package com.ptssam.backendapi.domain.personas;

import com.ptssam.backendapi.domain.personas.dto.PersonaDraft;
import com.ptssam.backendapi.domain.personas.service.PersonaService;
import com.ptssam.backendapi.global.security.JwtService;
import com.ptssam.backendapi.support.TestHttp;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.TestPropertySource;
import org.springframework.test.web.reactive.server.WebTestClient;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Mono;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.ObjectMapper;

import java.time.Duration;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.UUID;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT, properties = "aws.s3.enabled=false")
@ActiveProfiles({"local", "test"})
@TestPropertySource("classpath:application-test.properties")
@DisplayName("최초 페르소나 구성 등록·공개 조회")
class InitialPersonaIntegrationTest {
    private static final Duration TIMEOUT = Duration.ofSeconds(10);
    private static final String PATH = "/api/project/{projectId}/personas/initial";

    @LocalServerPort int port;
    @Autowired DatabaseClient db;
    @Autowired PersonaService service;
    @Autowired JwtService jwt;
    @Autowired ObjectMapper mapper;

    private WebTestClient client;
    private long owner, project, position, gender, affinity, specialty;
    private List<Map<String, Object>> fields;
    private List<PersonaDraft> drafts;
    private final String code = UUID.randomUUID().toString();

    @BeforeEach
    void fixture() {
        client = TestHttp.client(port, TIMEOUT);
        owner = createUser();
        project = createProject(owner);
        position = lookup("persona_positions", "persona_position_id", "직책");
        gender = lookup("persona_genders", "persona_gender_id", "성별");
        affinity = lookup("persona_affinities", "persona_affinity_id", "우호도");
        fields = db.sql("""
                SELECT persona_field_id, code, name FROM persona_fields
                WHERE code IN ('FINANCE','TECHNOLOGY','SECURITY','DOMAIN','OPERATIONS') ORDER BY persona_field_id
                """).fetch().all().collectList().block(TIMEOUT);
        assertThat(fields).hasSize(5);
        specialty = specialty(project, field(0));
        drafts = new ArrayList<>();
        for (int i = 0; i < fields.size(); i++) {
            drafts.add(new PersonaDraft("위원" + i, position, field(i), i == 0 ? specialty : null, gender, affinity));
        }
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
        return db.sql("INSERT INTO projects(user_id,title,status) VALUES (:u,'테스트','PROCESSING') RETURNING id")
                .bind("u", user).mapValue(Long.class).one().block(TIMEOUT);
    }
}
