package com.ptssam.backendapi.domain.personas;

import com.ptssam.backendapi.domain.personas.dto.PersonaDraft;
import com.ptssam.backendapi.global.security.JwtService;
import com.ptssam.backendapi.support.TestHttp;
import io.r2dbc.spi.ConnectionFactory;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.TestInstance;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.core.io.ClassPathResource;
import org.springframework.http.MediaType;
import org.springframework.r2dbc.connection.init.ResourceDatabasePopulator;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.test.annotation.DirtiesContext;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.context.TestPropertySource;
import org.springframework.test.web.reactive.server.WebTestClient;
import tools.jackson.databind.ObjectMapper;

import java.time.Duration;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;

import static org.assertj.core.api.Assertions.assertThat;

@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT)
@ActiveProfiles({"local", "test"})
@TestPropertySource(locations = "classpath:application-test.properties", properties = {
        "spring.sql.init.mode=never", "aws.s3.enabled=false", "app.dev-seed.enabled=false",
        "app.document-jobs.dispatch.enabled=false", "app.persona-jobs.dispatch.enabled=false",
        "app.file-parsing.dispatch.enabled=false"
})
@DirtiesContext(classMode = DirtiesContext.ClassMode.AFTER_CLASS)
@TestInstance(TestInstance.Lifecycle.PER_CLASS)
@DisplayName("[API] 프로젝트 위원 구성의 단일 위원 수정")
class PersonaRevisionIntegrationTest {
    private static final String SCHEMA = "persona_revision_" + UUID.randomUUID().toString().replace("-", "");
    private static final Duration WAIT = Duration.ofSeconds(10);
    private static final String PATH = "/api/project/{project}/persona-sets/{set}/members/{persona}/revisions";
    private static final long PROJECT = 1;
    private static final List<String> TABLES = List.of("projects", "persona_sets", "personas", "persona_set_members",
            "persona_generation_jobs", "questions", "sessions", "session_personas");

    @Autowired DatabaseClient db;
    @Autowired ConnectionFactory factory;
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

    @BeforeAll
    void createSchema() {
        assertThat(db.sql("SELECT current_database()").mapValue(String.class).one().block(WAIT)).isEqualTo("ptssam_test");
        exec("CREATE SCHEMA " + SCHEMA);
        schemaCreated = true;
        assertThat(db.sql("SELECT array_to_string(current_schemas(false), ',')").mapValue(String.class).one().block(WAIT))
                .isEqualTo(SCHEMA);
    }

    @AfterAll
    void removeSchema() {
        if (schemaCreated) exec("DROP SCHEMA " + SCHEMA + " CASCADE");
    }

    @BeforeEach
    void seed() {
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

        var after = snapshot();
        var additions = Map.of("persona_sets", 1, "personas", 1, "persona_set_members", old.size(), "persona_generation_jobs", 1);
        before.forEach((table, rows) -> assertThat(after.get(table)).as("기존 행 보존 및 정확한 증가량: %s", table)
                .containsAll(rows).hasSize(rows.size() + additions.getOrDefault(table, 0)));
    }

    @Test
    @DisplayName("동일한 입력이면 원본 구성 ID를 200으로 반환하고 아무 행도 바꾸지 않는다")
    void identicalDraftDoesNotWrite() {
        var before = snapshot();
        assertThat(responseSet(post(PROJECT, source, target, ownerToken, true, draft(target)), 200)).isEqualTo(source);
        assertThat(snapshot()).isEqualTo(before);
    }

    @ParameterizedTest(name = "{0} 선택지가 비활성이면 변경 전체를 거절한다")
    @ValueSource(strings = {"직책", "분야", "세부분야", "성별", "우호도"})
    void rejectsInactiveChoice(String choice) {
        String condition = switch (choice) {
            case "직책" -> "persona_positions SET is_active=false WHERE persona_position_id=" + changed.positionId();
            case "분야" -> "persona_fields SET is_active=false WHERE persona_field_id=" + changed.fieldId();
            case "세부분야" -> "project_persona_specialties SET is_active=false WHERE project_persona_specialty_id=" + changed.specialtyId();
            case "성별" -> "persona_genders SET is_active=false WHERE persona_gender_id=" + changed.genderId();
            case "우호도" -> "persona_affinities SET is_active=false WHERE persona_affinity_id=" + changed.affinityId();
            default -> throw new AssertionError(choice);
        };
        exec("UPDATE " + condition);
        reject(PROJECT, source, target, ownerToken, true, changed, 400);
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
        for (String table : TABLES) {
            state.put(table, db.sql("SELECT to_jsonb(t)::text FROM " + table + " t ORDER BY 1")
                    .mapValue(String.class).all().collectList().block(WAIT));
        }
        return state;
    }

    private WebTestClient.ResponseSpec post(long project, long set, long persona, String token, boolean csrf, PersonaDraft body) {
        var request = http.post().uri(PATH, project, set, persona).contentType(MediaType.APPLICATION_JSON);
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
