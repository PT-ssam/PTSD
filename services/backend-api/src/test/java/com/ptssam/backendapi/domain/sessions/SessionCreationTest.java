package com.ptssam.backendapi.domain.sessions;

import com.ptssam.backendapi.support.TestHttp;
import com.ptssam.backendapi.global.security.JwtService;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Named;
import org.junit.jupiter.api.Nested;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.junit.jupiter.params.provider.MethodSource;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.http.MediaType;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.TestPropertySource;
import org.springframework.test.web.reactive.server.WebTestClient;
import tools.jackson.databind.ObjectMapper;

import java.time.Duration;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.stream.Stream;

import static org.assertj.core.api.Assertions.assertThat;

@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT, properties =
        "spring.sql.init.data-locations=classpath:db/local/session-seed.sql,classpath:fixtures/session-personas.sql")
@ActiveProfiles({"local", "test"})
@TestPropertySource("classpath:application-test.properties")
@DisplayName("[API] 세션 생성 · POST /api/sessions")
class SessionCreationTest {

    private static final Duration TIMEOUT = Duration.ofSeconds(10);
    private static final long OWN_PROJECT = 1L;

    @Autowired DatabaseClient database;
    @Autowired JwtService jwtService;
    @Autowired ObjectMapper mapper;
    @LocalServerPort int port;

    private WebTestClient client;
    private long userId;
    private String accessToken;

    @BeforeEach
    void setUp() {
        client = TestHttp.client(port, TIMEOUT);
        userId = database.sql("SELECT user_id FROM projects WHERE id = :projectId")
                .bind("projectId", OWN_PROJECT).mapValue(Long.class).one().block(TIMEOUT);
        accessToken = jwtService.createAccessToken(userId, 0);
    }

    @Nested
    @DisplayName("세션 생성 · 프로젝트 상태·소유권")
    class Creation {

        @ParameterizedTest(name = "{0}")
        @CsvSource({
                "기존 요청은 연습 모드, '{\"projectId\":1}', PRACTICE",
                "명시적 null은 연습 모드, '{\"projectId\":1,\"mode\":null}', PRACTICE",
                "구성과 참여자의 null은 최초 구성 전원, '{\"projectId\":1,\"personaSetId\":null,\"participantPersonaIds\":null}', PRACTICE",
                "연습 모드 지정, '{\"projectId\":1,\"mode\":\"PRACTICE\"}', PRACTICE",
                "실전 모드 지정, '{\"projectId\":1,\"mode\":\"REAL\"}', REAL"
        })
        @DisplayName("요청한 모드로 준비 세션을 생성하고 ID를 반환한다")
        void createsReadySession(String description, String json, String expectedMode) {
            var response = create(json, accessToken)
                    .expectStatus().isCreated()
                    .expectBody().jsonPath("$.data.sessionId").isNotEmpty().returnResult();
            // 응답의 ID가 실제 저장된 세션을 가리키는지 확인한다.
            var sessionId = Long.parseLong(mapper.readTree(response.getResponseBody())
                    .path("data").path("sessionId").asString());

            var stored = database.sql("""
                    SELECT project_id, user_id, status::text AS status, mode::text AS mode
                    FROM sessions WHERE id = :sessionId
                    """)
                    .bind("sessionId", sessionId)
                    .map((row, metadata) -> new StoredSession(
                            row.get("project_id", Long.class),
                            row.get("user_id", Long.class),
                            row.get("status", String.class), row.get("mode", String.class)))
                    .one().block(TIMEOUT);

            assertThat(stored).isEqualTo(new StoredSession(OWN_PROJECT, userId, "READY", expectedMode));
            long initial = initialSet(OWN_PROJECT);
            assertParticipants(sessionId, initial, members(initial));
        }

        @ParameterizedTest(name = "{index}. {0}")
        @MethodSource("com.ptssam.backendapi.domain.sessions.SessionCreationTest#unavailableProjectCases")
        @DisplayName("다른 사용자 소유 또는 없는 프로젝트에는 404를 반환한다")
        void hidesUnavailableProject(long projectId) {
            create(Map.of("projectId", projectId), accessToken)
                    .expectStatus().isNotFound()
                    .expectBody().jsonPath("$.message").isEqualTo("프로젝트를 찾을 수 없습니다.");
        }

        @Test
        @DisplayName("소유한 프로젝트라도 준비 전이면 409를 반환한다")
        void rejectsProjectThatIsNotReady() {
            long projectId = database.sql("""
                    INSERT INTO projects (user_id, title) VALUES (:userId, '준비 중')
                    RETURNING id
                    """).bind("userId", userId).mapValue(Long.class).one().block(TIMEOUT);

            create(Map.of("projectId", projectId), accessToken)
                    .expectStatus().isEqualTo(409);
        }

        @Test
        @DisplayName("삭제된 프로젝트에는 404를 반환한다")
        void hidesDeletedProject() {
            long projectId = database.sql("""
                    INSERT INTO projects (user_id, title, status, deleted_at)
                    VALUES (:userId, '삭제됨', 'READY', CURRENT_TIMESTAMP)
                    RETURNING id
                    """).bind("userId", userId).mapValue(Long.class).one().block(TIMEOUT);

            create(Map.of("projectId", projectId), accessToken).expectStatus().isNotFound();
        }
    }

    @Nested
    @DisplayName("입력·인증 검증")
    class RequestValidation {

        @ParameterizedTest(name = "{index}. {0}")
        @MethodSource("com.ptssam.backendapi.domain.sessions.SessionCreationTest#invalidProjectIdCases")
        @DisplayName("프로젝트 ID가 빠졌거나 양수가 아니면 400을 반환한다")
        void rejectsInvalidProjectId(String body) {
            create(mapper.readTree(body), accessToken).expectStatus().isBadRequest();
        }

        @ParameterizedTest(name = "{0}")
        @CsvSource({"미지원 모드, CUSTOM", "숫자 모드, 1"})
        @DisplayName("지원하지 않는 모드는 400을 반환한다")
        void rejectsUnknownMode(String description, String mode) {
            Object input = mode.equals("1") ? 1 : mode;
            create(Map.of("projectId", OWN_PROJECT, "mode", input), accessToken).expectStatus().isBadRequest();
        }

        @Test
        @DisplayName("액세스 토큰이 없으면 401을 반환한다")
        void requiresAuthentication() {
            create(Map.of("projectId", OWN_PROJECT), null).expectStatus().isUnauthorized();
        }
    }

    @ParameterizedTest(name = "{0} 모드에서 별도 구성의 요청 참여자만 저장한다")
    @ValueSource(strings = {"PRACTICE", "REAL"})
    void storesExplicitParticipants(String mode) {
        long set = alternateSet();
        var all = members(set);
        var selected = mode.equals("REAL") ? all.reversed() : List.of(all.getLast(), all.getFirst());
        var response = create(Map.of("projectId", OWN_PROJECT, "mode", mode, "personaSetId", set,
                        "participantPersonaIds", selected), accessToken)
                .expectStatus().isCreated().expectBody().returnResult();
        long session = Long.parseLong(mapper.readTree(response.getResponseBody()).path("data").path("sessionId").asString());
        assertParticipants(session, set, selected);
    }

    @Test
    @DisplayName("실전 7명 구성에서 4명은 거절하고 5명만 선택하면 생성·조회할 수 있다")
    void createsRealSessionWithFiveOfSevenMembers() {
        long set = copyInitialMembers();
        for (int order = 5; order < 7; order++) {
            database.sql("""
                    WITH extra AS (
                        INSERT INTO personas(project_id,name,persona_position_id,persona_field_id,
                            persona_gender_id,persona_affinity_id,prompt)
                        SELECT project_id,name,persona_position_id,persona_field_id,
                            persona_gender_id,persona_affinity_id,prompt
                        FROM personas WHERE persona_id=:original
                        RETURNING persona_id
                    )
                    INSERT INTO persona_set_members(persona_set_id,persona_id,display_order)
                    SELECT :set,persona_id,:order FROM extra
                    """).bind("original", members(initialSet(OWN_PROJECT)).getFirst())
                    .bind("set", set).bind("order", order).then().block(TIMEOUT);
        }
        database.sql("INSERT INTO persona_generation_jobs(persona_set_id,status,completed_at) VALUES (:s,'SUCCEEDED',now())")
                .bind("s", set).then().block(TIMEOUT);
        var all = database.sql("SELECT persona_id FROM persona_set_members WHERE persona_set_id=:s ORDER BY display_order")
                .bind("s", set).mapValue(Long.class).all().collectList().block(TIMEOUT);
        assertThat(all).hasSize(7);

        assertRejected(OWN_PROJECT, Map.of("projectId", OWN_PROJECT, "mode", "REAL", "personaSetId", set,
                "participantPersonaIds", all.subList(0, 4)), 400);
        var selected = all.subList(2, 7);
        var response = create(Map.of("projectId", OWN_PROJECT, "mode", "REAL", "personaSetId", set,
                "participantPersonaIds", selected), accessToken).expectStatus().isCreated().expectBody().returnResult();
        long session = Long.parseLong(mapper.readTree(response.getResponseBody()).path("data").path("sessionId").asString());
        assertParticipants(session, set, selected);

        client.get().uri("/api/project/{projectId}/sessions/{sessionId}/personas", OWN_PROJECT, session)
                .headers(headers -> headers.setBearerAuth(accessToken)).exchange().expectStatus().isOk().expectBody()
                .jsonPath("$.data.personas.length()").isEqualTo(7)
                .jsonPath("$.data.participantPersonaIds").isEqualTo(selected.stream().map(String::valueOf).toList());
    }

    @Test
    @DisplayName("실전에서 참여자를 생략해도 전체 구성원이 4명이면 생성할 수 없다")
    void rejectsImplicitRealRosterUnderMinimum() {
        long set = copyInitialMembers();
        database.sql("DELETE FROM persona_set_members WHERE persona_set_id=:s AND display_order=4")
                .bind("s", set).then().block(TIMEOUT);
        database.sql("INSERT INTO persona_generation_jobs(persona_set_id,status,completed_at) VALUES (:s,'SUCCEEDED',now())")
                .bind("s", set).then().block(TIMEOUT);
        assertRejected(OWN_PROJECT, Map.of("projectId", OWN_PROJECT, "mode", "REAL", "personaSetId", set), 400);
    }

    @ParameterizedTest(name = "{0} 참여 요청은 400이고 세션과 참여자는 저장되지 않는다")
    @ValueSource(strings = {"빈 배열", "중복", "0", "음수", "같은 프로젝트의 다른 구성원", "다른 프로젝트의 구성원", "실전 일부"})
    void rejectsInvalidParticipants(String scenario) {
        long set = initialSet(OWN_PROJECT);
        var all = members(set);
        var selected = switch (scenario) {
            case "빈 배열" -> List.<Long>of();
            case "중복" -> List.of(all.getFirst(), all.getFirst());
            case "0" -> List.of(all.getFirst(), 0L);
            case "음수" -> List.of(all.getFirst(), -1L);
            case "같은 프로젝트의 다른 구성원" -> List.of(all.getFirst(), members(alternateSet()).getFirst());
            case "다른 프로젝트의 구성원" -> List.of(all.getFirst(), members(initialSet(2)).getFirst());
            case "실전 일부" -> List.of(all.getFirst());
            default -> throw new AssertionError(scenario);
        };
        assertRejected(OWN_PROJECT, Map.of("projectId", OWN_PROJECT, "personaSetId", set,
                "mode", scenario.equals("실전 일부") ? "REAL" : "PRACTICE", "participantPersonaIds", selected), 400);
    }

    @ParameterizedTest(name = "{0} 명시 구성은 404를 반환한다")
    @ValueSource(strings = {"다른 프로젝트의", "존재하지 않는"})
    void hidesUnavailableSet(String scenario) {
        long set = scenario.equals("존재하지 않는") ? Long.MAX_VALUE : initialSet(2);
        assertRejected(OWN_PROJECT, Map.of("projectId", OWN_PROJECT, "personaSetId", set), 404);
    }

    @Test
    @DisplayName("준비된 프로젝트에 최초 구성이 없으면 409를 반환한다")
    void requiresInitialSet() {
        long project = database.sql("INSERT INTO projects(user_id,title,status) VALUES (:u,'최초 구성 없음','READY') RETURNING id")
                .bind("u", userId).mapValue(Long.class).one().block(TIMEOUT);
        assertRejected(project, Map.of("projectId", project), 409);
    }

    @ParameterizedTest(name = "{0} 상태의 명시 구성은 409이며 최초 구성으로 대체하지 않는다")
    @ValueSource(strings = {"작업 없음", "PENDING", "DISPATCHED", "FAILED"})
    void requiresSucceededJob(String status) {
        long set = copyInitialMembers();
        if (!status.equals("작업 없음")) {
            database.sql("""
                    INSERT INTO persona_generation_jobs(persona_set_id,status,completed_at)
                    VALUES (:s,CAST(:status AS persona_generation_job_status),
                            CASE WHEN :status='FAILED' THEN now() END)
                    """).bind("s", set).bind("status", status).then().block(TIMEOUT);
        }
        assertRejected(OWN_PROJECT, Map.of("projectId", OWN_PROJECT, "personaSetId", set), 409);
    }

    @Test
    @DisplayName("참여자 저장 중 DB 오류가 발생하면 세션과 참여자 저장 전체를 롤백한다")
    void rollsBackFailedParticipantWrite() {
        long set = copyInitialMembers();
        // 이 요청만 사용하는 위원으로 교체해 다른 세션의 쓰기에는 영향을 주지 않는다.
        long original = members(set).getLast();
        long replacement = database.sql("""
                INSERT INTO personas(project_id,name,persona_position_id,persona_field_id,persona_gender_id,persona_affinity_id,prompt)
                SELECT project_id,name,persona_position_id,persona_field_id,persona_gender_id,persona_affinity_id,prompt
                FROM personas WHERE persona_id=:id RETURNING persona_id
                """).bind("id", original).mapValue(Long.class).one().block(TIMEOUT);
        database.sql("UPDATE persona_set_members SET persona_id=:r WHERE persona_set_id=:s AND persona_id=:o")
                .bind("r", replacement).bind("s", set).bind("o", original).then().block(TIMEOUT);
        database.sql("INSERT INTO persona_generation_jobs(persona_set_id,status,completed_at) VALUES (:s,'SUCCEEDED',now())")
                .bind("s", set).then().block(TIMEOUT);
        String constraint = "test_session_member_" + replacement;
        database.sql("ALTER TABLE session_personas ADD CONSTRAINT " + constraint + " CHECK (persona_id <> " + replacement + ") NOT VALID")
                .then().block(TIMEOUT);
        try {
            var before = storedCounts(OWN_PROJECT);
            create(Map.of("projectId", OWN_PROJECT, "personaSetId", set), accessToken).expectStatus().is5xxServerError();
            assertThat(storedCounts(OWN_PROJECT)).isEqualTo(before);
        } finally {
            database.sql("ALTER TABLE session_personas DROP CONSTRAINT " + constraint).then().block(TIMEOUT);
        }
        var retry = create(Map.of("projectId", OWN_PROJECT, "personaSetId", set), accessToken)
                .expectStatus().isCreated().expectBody().returnResult();
        long session = Long.parseLong(mapper.readTree(retry.getResponseBody()).path("data").path("sessionId").asString());
        assertParticipants(session, set, members(set));
    }

    @Nested
    @DisplayName("이전 회차의 페르소나 구성 재사용")
    class SourceSession {

        @ParameterizedTest(name = "이전 {0} 회차의 구성만 재사용하고 원본을 보존한다")
        @ValueSource(strings = {"PRACTICE", "REAL"})
        void reusesSourceSet(String sourceMode) {
            long set = alternateSet();
            var roster = members(set);
            var previous = sourceMode.equals("REAL") ? roster : List.of(roster.getFirst());
            long source = endedSession(OWN_PROJECT, userId, set, sourceMode);
            for (long member : previous) {
                database.sql("INSERT INTO session_personas(session_id,persona_id) VALUES (:s,:m)")
                        .bind("s", source).bind("m", member).then().block(TIMEOUT);
            }
            database.sql("INSERT INTO questions(persona_id,question_text) VALUES (:id,'이전 회차의 질문')")
                    .bind("id", roster.getLast()).then().block(TIMEOUT);
            var original = database.sql("SELECT to_jsonb(s)::text FROM sessions s WHERE id=:id")
                    .bind("id", source).mapValue(String.class).one();
            var membership = database.sql("""
                    SELECT persona_id, display_order FROM persona_set_members
                    WHERE persona_set_id=:s ORDER BY display_order
                    """).bind("s", set).fetch().all().collectList();
            var originalRow = original.block(TIMEOUT);
            var originalMembers = membership.block(TIMEOUT);
            var generationCounts = sourceGenerationCounts();

            long full = createFrom(Map.of("projectId", OWN_PROJECT, "sourceSessionId", source));
            var selected = List.of(roster.getLast(), roster.get(1));
            long subset = createFrom(Map.of("projectId", OWN_PROJECT, "sourceSessionId", Long.toString(source),
                    "participantPersonaIds", selected));
            assertThat(List.of(source, full, subset)).doesNotHaveDuplicates();
            assertParticipants(full, set, roster);
            assertParticipants(subset, set, selected);
            for (long id : List.of(full, subset)) {
                assertThat(database.sql("""
                        SELECT count(*) FROM sessions WHERE id=:id AND project_id=:p AND user_id=:u
                          AND mode='PRACTICE' AND status='READY' AND started_at IS NULL AND ended_at IS NULL
                        """).bind("id", id).bind("p", OWN_PROJECT).bind("u", userId)
                        .mapValue(Long.class).one().block(TIMEOUT)).isOne();
            }
            assertThat(original.block(TIMEOUT)).isEqualTo(originalRow);
            assertThat(membership.block(TIMEOUT)).isEqualTo(originalMembers);
            assertParticipants(source, set, previous);
            assertThat(sourceGenerationCounts()).isEqualTo(generationCounts);
        }

        @Test
        @DisplayName("유효한 이전 회차와 해당 구성 ID를 함께 지정해도 400을 반환한다")
        void rejectsBothSelectors() {
            long set = alternateSet();
            long source = endedSession(OWN_PROJECT, userId, set, "PRACTICE");
            assertRejected(OWN_PROJECT, Map.of("projectId", OWN_PROJECT, "sourceSessionId", source, "personaSetId", set), 400);
        }

        @Test
        @DisplayName("같은 소유자의 다른 프로젝트·다른 사용자 회차·없는 회차를 404로 숨긴다")
        void hidesOutOfScopeSources() {
            long otherProject = database.sql("INSERT INTO projects(user_id,title,status) VALUES (:u,'다른 프로젝트','READY') RETURNING id")
                    .bind("u", userId).mapValue(Long.class).one().block(TIMEOUT);
            long otherSet = database.sql("INSERT INTO persona_sets(project_id) VALUES (:p) RETURNING persona_set_id")
                    .bind("p", otherProject).mapValue(Long.class).one().block(TIMEOUT);
            long otherUser = database.sql("SELECT user_id FROM projects WHERE id=2").mapValue(Long.class).one().block(TIMEOUT);
            for (long source : List.of(endedSession(otherProject, userId, otherSet, "PRACTICE"),
                    endedSession(2, otherUser, initialSet(2), "PRACTICE"),
                    endedSession(OWN_PROJECT, otherUser, alternateSet(), "PRACTICE"), Long.MAX_VALUE)) {
                assertRejected(OWN_PROJECT, Map.of("projectId", OWN_PROJECT, "sourceSessionId", source), 404);
            }
        }

        @Test
        @DisplayName("구성 없는 과거 회차는 현재 최초 구성으로 대체하지 않고 409를 반환한다")
        void rejectsLegacySourceWithoutSet() {
            long source = endedSession(OWN_PROJECT, userId, null, "PRACTICE");
            assertRejected(OWN_PROJECT, Map.of("projectId", OWN_PROJECT, "sourceSessionId", source), 409);
        }

        @Test
        @DisplayName("이전 회차 ID의 소수·공백 문자열·비정수 타입·범위 초과·비양수를 400으로 거절한다")
        void rejectsInvalidSourceIds() {
            long source = endedSession(OWN_PROJECT, userId, alternateSet(), "PRACTICE");
            for (Object invalid : List.of(source + 0.9, " " + source + " ", "", "x", true, 0, -1,
                    new java.math.BigInteger("9223372036854775808"))) {
                assertRejected(OWN_PROJECT, Map.of("projectId", OWN_PROJECT, "sourceSessionId", invalid), 400);
            }
        }
    }

    private long endedSession(long project, long owner, Long set, String mode) {
        var insert = database.sql("""
                INSERT INTO sessions(project_id,user_id,persona_set_id,mode,status,started_at,ended_at)
                VALUES (:p,:u,:s,CAST(:mode AS session_mode),'ENDED',now()-interval '2 hours',now()-interval '1 hour')
                RETURNING id
                """).bind("p", project).bind("u", owner).bind("mode", mode);
        return (set == null ? insert.bindNull("s", Long.class) : insert.bind("s", set))
                .mapValue(Long.class).one().block(TIMEOUT);
    }

    private long createFrom(Map<String, ?> request) {
        var response = create(request, accessToken).expectStatus().isCreated().expectBody().returnResult();
        return Long.parseLong(mapper.readTree(response.getResponseBody()).path("data").path("sessionId").asString());
    }

    private Map<String, Object> sourceGenerationCounts() {
        return database.sql("""
                SELECT (SELECT count(*) FROM persona_sets WHERE project_id=:p) AS sets,
                       (SELECT count(*) FROM persona_generation_jobs JOIN persona_sets USING (persona_set_id)
                         WHERE project_id=:p) AS jobs,
                       (SELECT count(*) FROM questions JOIN personas USING (persona_id)
                         WHERE project_id=:p) AS questions
                """).bind("p", OWN_PROJECT).fetch().one().block(TIMEOUT);
    }

    private long initialSet(long project) {
        return database.sql("SELECT initial_persona_set_id FROM projects WHERE id=:p")
                .bind("p", project).mapValue(Long.class).one().block(TIMEOUT);
    }

    private long alternateSet() {
        return database.sql("""
                SELECT min(s.persona_set_id) FROM persona_sets s JOIN projects p ON p.id=s.project_id
                WHERE p.id=:p AND s.persona_set_id<>p.initial_persona_set_id
                """).bind("p", OWN_PROJECT).mapValue(Long.class).one().block(TIMEOUT);
    }

    private long copyInitialMembers() {
        long set = database.sql("INSERT INTO persona_sets(project_id) VALUES (:p) RETURNING persona_set_id")
                .bind("p", OWN_PROJECT).mapValue(Long.class).one().block(TIMEOUT);
        database.sql("""
                INSERT INTO persona_set_members(persona_set_id,persona_id,display_order)
                SELECT :s,persona_id,display_order FROM persona_set_members WHERE persona_set_id=:initial
                """).bind("s", set).bind("initial", initialSet(OWN_PROJECT)).then().block(TIMEOUT);
        return set;
    }

    private List<Long> members(long set) {
        var ids = database.sql("SELECT persona_id FROM persona_set_members WHERE persona_set_id=:s ORDER BY display_order")
                .bind("s", set).mapValue(Long.class).all().collectList().block(TIMEOUT);
        assertThat(ids).hasSize(5);
        return ids;
    }

    private void assertParticipants(long session, long set, List<Long> expected) {
        assertThat(database.sql("SELECT persona_set_id FROM sessions WHERE id=:id")
                .bind("id", session).mapValue(Long.class).one().block(TIMEOUT)).isEqualTo(set);
        assertThat(database.sql("SELECT persona_id FROM session_personas WHERE session_id=:id")
                .bind("id", session).mapValue(Long.class).all().collectList().block(TIMEOUT))
                .containsExactlyInAnyOrderElementsOf(expected);
    }

    private void assertRejected(long project, Map<String, ?> request, int status) {
        var before = storedCounts(project);
        create(request, accessToken).expectStatus().isEqualTo(status);
        assertThat(storedCounts(project)).isEqualTo(before);
    }

    private Map<String, Object> storedCounts(long project) {
        return database.sql("""
                SELECT count(DISTINCT s.id) AS sessions, count(sp.persona_id) AS participants
                FROM sessions s LEFT JOIN session_personas sp ON sp.session_id=s.id WHERE s.project_id=:p
                """).bind("p", project).fetch().one().block(TIMEOUT);
    }

    @ParameterizedTest(name = "{0}에 앞뒤 공백이 있으면 400을 반환한다")
    @ValueSource(strings = {"projectId", "personaSetId", "participantPersonaIds"})
    @DisplayName("세션 생성 ID는 숫자 문자열 양끝의 공백을 거절한다")
    void rejectsPaddedId(String field) {
        long set = initialSet(OWN_PROJECT);
        long member = members(set).getFirst();
        var request = new HashMap<String, Object>();
        request.put("projectId", Long.toString(OWN_PROJECT));
        request.put("personaSetId", Long.toString(set));
        request.put("participantPersonaIds", List.of(Long.toString(member)));
        create(request, accessToken).expectStatus().isCreated();

        if (field.equals("participantPersonaIds")) {
            request.put(field, List.of(" " + member + " "));
        } else {
            request.put(field, " " + request.get(field) + " ");
        }
        assertRejected(OWN_PROJECT, request, 400);
    }

    @Test
    @DisplayName("프로젝트 ID가 1.9이면 400을 반환하고 프로젝트 1에 세션과 참여자를 저장하지 않는다")
    void fractionalProjectId() {
        assertRejected(1L, Map.of("projectId", 1.9), 400);
    }

    private WebTestClient.ResponseSpec create(Object body, String token) {
        var csrf = client.get().uri("/api/user/csrf").exchange()
                .expectStatus().isOk().expectBody().returnResult();
        var csrfData = mapper.readTree(csrf.getResponseBody()).path("data");

        var request = client.post().uri("/api/sessions")
                .contentType(MediaType.APPLICATION_JSON)
                .cookie("XSRF-TOKEN", csrf.getResponseCookies().getFirst("XSRF-TOKEN").getValue())
                .header(csrfData.path("headerName").asString(), csrfData.path("token").asString());
        if (token != null) {
            request.headers(headers -> headers.setBearerAuth(token));
        }
        return request.bodyValue(body).exchange();
    }

    private record StoredSession(long projectId, long userId, String status, String mode) {}

    static Stream<Named<Long>> unavailableProjectCases() {
        return Stream.of(
                Named.of("다른 회원의 프로젝트", 2L),
                Named.of("존재하지 않는 프로젝트", Long.MAX_VALUE));
    }

    static Stream<Named<String>> invalidProjectIdCases() {
        return Stream.of(
                Named.of("프로젝트 ID 누락", "{}"),
                Named.of("프로젝트 ID 0", "{\"projectId\":0}"));
    }
}
