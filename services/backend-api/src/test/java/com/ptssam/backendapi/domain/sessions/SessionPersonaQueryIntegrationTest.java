package com.ptssam.backendapi.domain.sessions;

import com.ptssam.backendapi.domain.personas.dto.PersonaSetResponse.Choice;
import com.ptssam.backendapi.domain.personas.dto.PersonaSetResponse.Member;
import com.ptssam.backendapi.domain.personas.dto.PersonaSetResponse.Specialty;
import com.ptssam.backendapi.global.security.JwtService;
import com.ptssam.backendapi.support.TestHttp;
import io.r2dbc.spi.ConnectionFactory;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.TestInstance;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.core.io.ClassPathResource;
import org.springframework.r2dbc.connection.init.ResourceDatabasePopulator;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.test.annotation.DirtiesContext;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.context.TestPropertySource;
import org.springframework.test.web.reactive.server.WebTestClient;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.ObjectMapper;

import java.time.Duration;
import java.time.OffsetDateTime;
import java.util.ArrayList;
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
@DisplayName("[API] 프로젝트 회차별 페르소나 조회")
class SessionPersonaQueryIntegrationTest {
    private static final String SCHEMA = "session_query_" + UUID.randomUUID().toString().replace("-", "");
    private static final Duration WAIT = Duration.ofSeconds(10);
    private static final OffsetDateTime START = OffsetDateTime.parse("2026-01-10T09:00:00Z");
    private static final String PATH = "/api/project/{project}/sessions/{session}/personas";
    @Autowired DatabaseClient db;
    @Autowired ConnectionFactory factory;
    @Autowired JwtService jwt;
    @Autowired ObjectMapper mapper;
    @LocalServerPort int port;
    private boolean schemaCreated;
    private WebTestClient http;
    private long owner, project;
    private Choice position, field, gender, affinity;
    private Specialty specialty;
    private Panel initial;

    @DynamicPropertySource
    static void isolateConnections(DynamicPropertyRegistry registry) {
        registry.add("spring.r2dbc.properties.schema", () -> SCHEMA);
    }

    @BeforeAll
    void prepareSchema() {
        assertThat(db.sql("SELECT current_database()").mapValue(String.class).one().block(WAIT)).isEqualTo("ptssam_test");
        db.sql("CREATE SCHEMA " + SCHEMA).then().block(WAIT);
        schemaCreated = true;
        assertThat(db.sql("SELECT array_to_string(current_schemas(false), ',')")
                .mapValue(String.class).one().block(WAIT)).isEqualTo(SCHEMA);
        new ResourceDatabasePopulator(new ClassPathResource("schema.sql")).populate(factory).block(WAIT);
        position = choice("positions", "position", "직책");
        gender = choice("genders", "gender", "성별");
        affinity = choice("affinities", "affinity", "우호도");
        field = choice("fields", "field", "분야");
    }

    @AfterAll
    void removeSchema() {
        if (schemaCreated) db.sql("DROP SCHEMA " + SCHEMA + " CASCADE").then().block(WAIT);
    }

    @BeforeEach
    void prepareProject() {
        http = TestHttp.client(port, WAIT);
        owner = user();
        project = project(owner);
        long specialtyId = db.sql("""
                INSERT INTO project_persona_specialties(project_id,persona_field_id,name)
                VALUES (:p,:f,'세부분야') RETURNING project_persona_specialty_id
                """).bind("p", project).bind("f", Long.parseLong(field.id())).mapValue(Long.class).one().block(WAIT);
        specialty = new Specialty(Long.toString(specialtyId), "세부분야");
        initial = panel("최초");
        db.sql("UPDATE projects SET initial_persona_set_id=:s WHERE id=:p")
                .bind("s", initial.id()).bind("p", project).then().block(WAIT);
    }

    @Test
    @DisplayName("최근 시작 시각과 동률의 큰 ID를 우선하고 미시작 회차는 제외한다")
    void selectsLatestStartedSessionAndItsSet() {
        var alternate = panel("대체");
        long tied = session(project, initial.id(), START);
        long latest = session(project, alternate.id(), START);
        session(project, initial.id(), START.minusDays(1)); // 더 큰 ID여도 먼저 시작했다.
        long ready = session(project, alternate.id(), null);
        session(project(owner), null, START.plusDays(1)); // 같은 소유자의 다른 프로젝트
        participate(tied, initial, 1);
        participate(latest, alternate, 4, 0);
        participate(ready, alternate, 3, 2);

        assertView(get(project, "latest", owner), latest, alternate, 0, 4);
        assertView(get(project, tied, owner), tied, initial, 1);
        assertView(get(project, ready, owner), ready, alternate, 2, 3);
    }

    @Test
    @DisplayName("시작 이력이 없으면 최근 조회는 404이고 준비 회차는 ID로 조회된다")
    void readySessionIsOnlyAccessibleById() {
        get(project, "latest", owner).expectStatus().isNotFound();
        long ready = session(project, initial.id(), null);
        participate(ready, initial, 2);
        get(project, "latest", owner).expectStatus().isNotFound();
        assertView(get(project, ready, owner), ready, initial, 2);
    }

    @Test
    @DisplayName("선택된 과거 회차에 구성이 없으면 최초 구성이나 이전 회차로 대체하지 않고 409를 반환한다")
    void selectedLegacySessionConflicts() {
        long earlier = session(project, initial.id(), START);
        participate(earlier, initial, 0);
        long legacy = session(project, null, START.plusDays(1));
        get(project, "latest", owner).expectStatus().isEqualTo(409);
        get(project, legacy, owner).expectStatus().isEqualTo(409);
        assertView(get(project, earlier, owner), earlier, initial, 0);
    }

    @Test
    @DisplayName("정상 참여자와 같은 프로젝트의 다른 구성 위원이 섞이면 최근·지정 회차 모두 409를 반환한다")
    void rejectsMixedSetParticipantsOnBothRoutes() {
        var alternate = panel("대체");
        long started = session(project, alternate.id(), START);
        participate(started, alternate, 0);
        participate(started, initial, 1);
        get(project, "latest", owner).expectStatus().isEqualTo(409);
        get(project, started, owner).expectStatus().isEqualTo(409);
    }

    @Test
    @DisplayName("실전 구성 7명 중 실제 참여자가 4명이면 409, 5명이면 두 경로에서 조회된다")
    void requiresMinimumRealRosterOnBothRoutes() {
        var expanded = panel("확장", 7);
        long started = session(project, expanded.id(), START);
        db.sql("UPDATE sessions SET mode='REAL' WHERE id=:id").bind("id", started).then().block(WAIT);
        participate(started, expanded, 6, 0, 3, 1);
        get(project, "latest", owner).expectStatus().isEqualTo(409);
        get(project, started, owner).expectStatus().isEqualTo(409);

        participate(started, expanded, 2);
        assertView(get(project, "latest", owner), started, expanded, 0, 1, 2, 3, 6);
        assertView(get(project, started, owner), started, expanded, 0, 1, 2, 3, 6);
    }

    @Test
    @DisplayName("두 경로에서 미인증은 401, 타인·없는 프로젝트·삭제된 프로젝트는 404를 반환한다")
    void protectsBothRoutes() {
        long started = session(project, initial.id(), START);
        participate(started, initial, 0);
        long stranger = user();
        for (String selector : List.of("latest", Long.toString(started))) {
            get(project, selector, null).expectStatus().isUnauthorized();
            get(project, selector, stranger).expectStatus().isNotFound();
            get(Long.MAX_VALUE, selector, owner).expectStatus().isNotFound();
        }
        get(project, Long.MAX_VALUE, owner).expectStatus().isNotFound();
        get(project(owner), started, owner).expectStatus().isNotFound();
        db.sql("UPDATE projects SET deleted_at=now() WHERE id=:p").bind("p", project).then().block(WAIT);
        get(project, "latest", owner).expectStatus().isNotFound();
        get(project, started, owner).expectStatus().isNotFound();
    }

    private record Panel(long id, List<Member> members) {}

    private Panel panel(String label) {
        return panel(label, 5);
    }

    private Panel panel(String label, int count) {
        long set = db.sql("INSERT INTO persona_sets(project_id) VALUES (:p) RETURNING persona_set_id")
                .bind("p", project).mapValue(Long.class).one().block(WAIT);
        var members = new ArrayList<Member>();
        // PK 순서와 표시 순서를 반대로 만들어 응답의 정렬 기준을 구분한다.
        for (int order = count - 1; order >= 0; order--) {
            var insert = db.sql("""
                    INSERT INTO personas(project_id,name,persona_position_id,persona_field_id,persona_gender_id,
                                         persona_affinity_id,project_persona_specialty_id,prompt)
                    VALUES (:p,:name,:position,:field,:gender,:affinity,:specialty,'내부 프롬프트') RETURNING persona_id
                    """).bind("p", project).bind("name", label + order).bind("position", Long.parseLong(position.id()))
                    .bind("field", Long.parseLong(field.id())).bind("gender", Long.parseLong(gender.id()))
                    .bind("affinity", Long.parseLong(affinity.id()));
            var selected = order == 0 ? specialty : null;
            insert = selected == null ? insert.bindNull("specialty", Long.class) : insert.bind("specialty", Long.parseLong(selected.id()));
            long id = insert.mapValue(Long.class).one().block(WAIT);
            db.sql("INSERT INTO persona_set_members(persona_set_id,persona_id,display_order) VALUES (:s,:id,:ord)")
                    .bind("s", set).bind("id", id).bind("ord", order).then().block(WAIT);
            members.addFirst(new Member(Long.toString(id), label + order, order, position, field, selected, gender, affinity));
        }
        db.sql("INSERT INTO persona_generation_jobs(persona_set_id,status,completed_at) VALUES (:s,'SUCCEEDED',now())")
                .bind("s", set).then().block(WAIT);
        return new Panel(set, List.copyOf(members));
    }

    private Choice choice(String table, String key, String label) {
        long id = db.sql("INSERT INTO persona_" + table + "(code,name) VALUES ('QUERY',:name) RETURNING persona_" + key + "_id")
                .bind("name", label).mapValue(Long.class).one().block(WAIT);
        return new Choice(Long.toString(id), "QUERY", label);
    }

    private long user() {
        return db.sql("INSERT INTO users(email,password,name) VALUES (:e,'unused','소유자') RETURNING id")
                .bind("e", UUID.randomUUID() + "@example.invalid").mapValue(Long.class).one().block(WAIT);
    }

    private long project(long user) {
        return db.sql("INSERT INTO projects(user_id,title,status) VALUES (:u,:title,'READY') RETURNING id")
                .bind("u", user).bind("title", "조회 테스트 " + UUID.randomUUID()).mapValue(Long.class).one().block(WAIT);
    }

    private long session(long projectId, Long set, OffsetDateTime started) {
        var insert = db.sql("""
                INSERT INTO sessions(project_id,user_id,persona_set_id,started_at,status)
                VALUES (:p,:u,:s,:started,CAST(:status AS session_status)) RETURNING id
                """).bind("p", projectId).bind("u", owner).bind("status", started == null ? "READY" : "IN_PROGRESS");
        insert = set == null ? insert.bindNull("s", Long.class) : insert.bind("s", set);
        insert = started == null ? insert.bindNull("started", OffsetDateTime.class) : insert.bind("started", started);
        return insert.mapValue(Long.class).one().block(WAIT);
    }

    private void participate(long session, Panel panel, int... orders) {
        for (int order : orders) {
            db.sql("INSERT INTO session_personas(session_id,persona_id) VALUES (:s,:p)")
                    .bind("s", session).bind("p", Long.parseLong(panel.members().get(order).personaId())).then().block(WAIT);
        }
    }

    private WebTestClient.ResponseSpec get(long projectId, Object selector, Long user) {
        var request = http.get().uri(PATH, projectId, selector);
        if (user != null) {
            String token = jwt.createAccessToken(user, 0);
            request.headers(h -> h.setBearerAuth(token));
        }
        return request.exchange();
    }

    private void assertView(WebTestClient.ResponseSpec response, long session, Panel panel, int... orders) {
        var participants = new ArrayList<String>();
        for (int order : orders) participants.add(panel.members().get(order).personaId());
        JsonNode expected = mapper.valueToTree(Map.of("sessionId", Long.toString(session),
                "personaSetId", Long.toString(panel.id()), "personas", panel.members(), "participantPersonaIds", participants));
        var body = response.expectStatus().isOk().expectBody().returnResult().getResponseBody();
        assertThat(mapper.readTree(body).path("data")).isEqualTo(expected);
    }
}
