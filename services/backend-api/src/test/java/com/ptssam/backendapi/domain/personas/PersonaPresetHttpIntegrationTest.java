package com.ptssam.backendapi.domain.personas;

import com.ptssam.backendapi.global.security.JwtService;
import com.ptssam.backendapi.support.TestHttp;
import io.r2dbc.spi.ConnectionFactory;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.DisplayName;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.core.io.ClassPathResource;
import org.springframework.http.HttpMethod;
import org.springframework.r2dbc.connection.init.ResourceDatabasePopulator;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.context.TestPropertySource;
import org.springframework.test.web.reactive.server.WebTestClient;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.ObjectMapper;
import tools.jackson.databind.node.ObjectNode;

import java.time.Duration;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.UUID;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.http.HttpMethod.*;

@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT)
@ActiveProfiles({"local", "test"})
@TestPropertySource(locations = "classpath:application-test.properties", properties = {
        "spring.sql.init.mode=never", "spring.r2dbc.pool.enabled=false", "aws.s3.enabled=false",
        "app.dev-seed.enabled=false", "app.persona-jobs.dispatch.enabled=false",
        "app.document-jobs.dispatch.enabled=false", "app.file-parsing.dispatch.enabled=false"
})
@DisplayName("심사위원 구성 보관함 HTTP 통합 테스트")
class PersonaPresetHttpIntegrationTest {
    private static final String BASE = "/api/persona-presets";
    private static final String DEST = "/api/project/2";
    private static final String SCHEMA = "preset_" + UUID.randomUUID().toString().replace("-", "");
    private static final Duration WAIT = Duration.ofSeconds(10);

    @Autowired DatabaseClient db;
    @Autowired ConnectionFactory factory;
    @Autowired JwtService jwt;
    @Autowired ObjectMapper mapper;
    @LocalServerPort int port;

    private WebTestClient http;
    private String owner, reader;
    private JsonNode members, specialties;
    private boolean createdSchema;

    @DynamicPropertySource
    static void isolate(DynamicPropertyRegistry properties) {
        properties.add("spring.r2dbc.properties.schema", () -> SCHEMA);
    }

    @BeforeEach
    void seed() {
        assertThat(db.sql("SELECT current_database()").mapValue(String.class).one().block(WAIT))
                .isEqualTo("ptssam_test");
        db.sql("CREATE SCHEMA " + SCHEMA).then().block(WAIT);
        createdSchema = true;
        assertThat(db.sql("SELECT current_schema()").mapValue(String.class).one().block(WAIT)).isEqualTo(SCHEMA);
        new ResourceDatabasePopulator(new ClassPathResource("schema.sql"),
                new ClassPathResource("db/local/session-seed.sql"), new ClassPathResource("fixtures/session-personas.sql"))
                .populate(factory).block(WAIT);
        db.sql("INSERT INTO questions(persona_id, question_text) SELECT persona_id, 'fixture' FROM personas")
                .then().block(WAIT);
        http = TestHttp.client(port, WAIT);
        owner = jwt.createAccessToken(number("SELECT user_id FROM projects WHERE id=1"), 0);
        reader = jwt.createAccessToken(number("SELECT user_id FROM projects WHERE id=2"), 0);
        specialties = get(DEST + "/persona-specialties", reader);
        members = mapper.valueToTree(List.of(
                member("OPERATIONS", "PRACTITIONER", "f1"),
                member("FINANCE", "PRACTITIONER", "f2"),
                member("FINANCE", "TEAM_LEAD", "f3"),
                member("OPERATIONS", "TEAM_LEAD", "f4"),
                member("FINANCE", "PROFESSOR", "f5")));
    }

    @AfterEach
    void cleanUp() {
        if (createdSchema) db.sql("DROP SCHEMA " + SCHEMA + " CASCADE").then().block(WAIT);
    }

    private long number(String sql) {
        return db.sql(sql).mapValue(Long.class).one().block(WAIT);
    }

    private JsonNode member(String field, String position, String avatar) {
        var choices = matching(specialties, "fieldCode", field).get("specialties");
        return mapper.valueToTree(Map.of("fieldCode", field, "positionCode", position,
                "genderCode", "FEMALE", "affinityCode", "NEUTRAL", "avatarId", avatar,
                "specialtyNames", List.of(choices.get(1).get("name"), choices.get(0).get("name"))));
    }

    @Test
    @DisplayName("숨긴 구성의 공유를 해제해도 미리 불러온 구성은 내 프로젝트에 저장할 수 있다")
    void hiddenSharedPresetCanBeRevokedWhileItsLoadedSnapshotCanStillBeConfirmed() {
        var created = create();
        String id = created.get("id").asString();
        String path = BASE + "/" + id;

        assertThat(matching(list(owner, "mine"), "id", id)).isEqualTo(created);
        assertDetail(owner, path, created);
        assertAbsent(list(reader, "mine"), id);
        assertAbsent(list(reader, "shared"), id);
        denied(GET, path, reader);

        mutate(PUT, path + "/sharing");
        var published = summary(created, false, true);
        assertThat(matching(list(reader, "shared"), "id", id)).isEqualTo(published);
        long setCount = number("SELECT count(*) FROM persona_sets");
        var loaded = assertDetail(reader, path, published);
        assertThat(number("SELECT count(*) FROM persona_sets")).isEqualTo(setCount);

        mutate(DELETE, path);
        assertAbsent(list(owner, "mine"), id);
        assertThat(matching(list(owner, "shared"), "id", id)).isEqualTo(summary(created, true, true));
        assertDetail(owner, path, summary(created, true, true));
        assertDetail(reader, path, published);

        mutate(DELETE, path + "/sharing");
        assertAbsent(list(reader, "shared"), id);
        assertAbsent(list(owner, "shared"), id);
        denied(GET, path, reader);
        denied(GET, path, owner);
        confirmInDestination(loaded);
    }

    @Test
    @DisplayName("위원과 세부 분야 순서만 바꾼 구성은 같은 계정에서 중복으로 처리한다")
    void reorderedRosterConflictsForSameOwner() {
        create();
        var reversedSeats = members.valueStream().toList().reversed();
        request(POST, BASE, owner, Map.of("name", "새 이름", "members", reversedSeats)).expectStatus().isEqualTo(409);
        var reordered = new ArrayList<JsonNode>();
        for (var member : members) {
            var copy = (ObjectNode) member.deepCopy();
            copy.set("specialtyNames", mapper.valueToTree(member.get("specialtyNames").valueStream().toList().reversed()));
            reordered.add(copy);
        }
        request(POST, BASE, owner, Map.of("name", "새 이름", "members", reordered)).expectStatus().isEqualTo(409);
        assertThat(list(owner, "mine").size()).isEqualTo(1);
        request(POST, BASE, reader, payload()).expectStatus().isCreated();
    }

    @Test
    @DisplayName("한 구성 안에서 아바타만 다른 동일 위원은 등록할 수 없다")
    void duplicateJudgeWithDifferentAvatarIsRejected() {
        var invalid = new ArrayList<>(members.valueStream().toList());
        var duplicate = (ObjectNode) members.get(0).deepCopy();
        invalid.set(1, duplicate.put("avatarId", "f2"));
        request(POST, BASE, owner, Map.of("name", "공통 구성", "members", invalid)).expectStatus().isBadRequest();
        assertThat(list(owner, "mine").size()).isZero();
    }

    @Test
    @DisplayName("같은 분야의 서로 다른 위원은 함께 등록할 수 있고 아바타만 바꾼 전체 구성도 새로 저장된다")
    void avatarChangeCreatesDistinctPreset() {
        var original = create();
        var variant = new ArrayList<>(members.valueStream().toList());
        var changed = (ObjectNode) members.get(0).deepCopy();
        variant.set(0, changed.put("avatarId", "f6"));
        var saved = data(request(POST, BASE, owner, Map.of("name", "공통 구성", "members", variant)), 201);
        assertThat(saved.get("id")).isNotEqualTo(original.get("id"));
        assertThat(get(BASE + "/" + saved.get("id").asString(), owner).get("members").valueStream().toList())
                .containsExactlyElementsOf(variant);
    }

    @Test
    @DisplayName("로그인이 필요하며 소유자만 구성을 공유하거나 숨길 수 있다")
    void onlyTheOwnerCanMutateAndEveryRouteRequiresAuthentication() {
        var created = create();
        String id = created.get("id").asString();
        String path = BASE + "/" + id;
        for (String uri : List.of(BASE + "?scope=mine", BASE + "?scope=shared", path)) {
            request(GET, uri, null, null).expectStatus().isUnauthorized();
        }
        request(POST, BASE, null, payload()).expectStatus().isUnauthorized();
        denied(PUT, path + "/sharing", reader);
        assertAbsent(list(reader, "shared"), id);
        mutate(PUT, path + "/sharing");
        for (var method : List.of(PUT, DELETE)) {
            request(method, path + "/sharing", null, null).expectStatus().isUnauthorized();
        }
        request(DELETE, path, null, null).expectStatus().isUnauthorized();
        denied(DELETE, path + "/sharing", reader);
        denied(DELETE, path, reader);
        assertDetail(reader, path, summary(created, false, true));
        assertThat(matching(list(owner, "mine"), "id", id)).isEqualTo(summary(created, true, true));
        mutate(DELETE, path + "/sharing");
        mutate(DELETE, path);
        denied(GET, path, owner);
        assertAbsent(list(owner, "mine"), id);
    }

    private void confirmInDestination(JsonNode loaded) {
        var initial = get(DEST + "/personas/initial", reader);
        var options = get("/api/persona-options", reader);
        var drafts = new ArrayList<Map<String, Object>>();
        for (var seat : loaded) {
            String field = seat.get("fieldCode").asString();
            var choices = matching(specialties, "fieldCode", field).get("specialties");
            var ids = new ArrayList<String>();
            for (var name : seat.get("specialtyNames")) {
                ids.add(matching(choices, "name", name.asString()).get("specialtyId").asString());
            }
            var draft = Map.of("name", field, "specialtyIds", ids,
                    "fieldId", option(options, "fields", seat.get("fieldCode")),
                    "positionId", option(options, "positions", seat.get("positionCode")),
                    "genderId", option(options, "genders", seat.get("genderCode")),
                    "affinityId", option(options, "affinities", seat.get("affinityCode")));
            drafts.add(Map.of("avatarId", seat.get("avatarId"), "draft", draft));
        }
        var result = data(request(POST, DEST + "/persona-sets", reader,
                Map.of("sourcePersonaSetId", initial.get("personaSetId"), "members", drafts)), 201);
        var saved = get(DEST + "/persona-sets/" + result.get("personaSetId").asString(), reader).get("personas");
        assertThat(saved.size()).isEqualTo(loaded.size());
        for (int i = 0; i < saved.size(); i++) {
            assertThat(saved.get(i).get("field").get("code")).isEqualTo(loaded.get(i).get("fieldCode"));
            assertThat(saved.get(i).get("avatarId")).isEqualTo(loaded.get(i).get("avatarId"));
        }
    }

    private JsonNode option(JsonNode options, String group, JsonNode code) {
        return matching(options.get(group), "code", code.asString()).get("id");
    }

    private JsonNode matching(JsonNode rows, String key, String value) {
        assertThat(rows.isArray()).isTrue();
        return rows.valueStream().filter(row -> row.path(key).asString("").equals(value)).findFirst().orElseThrow();
    }

    private void assertAbsent(JsonNode rows, String id) {
        assertThat(rows.isArray()).isTrue();
        assertThat(rows.valueStream().map(row -> row.path("id").asString())).doesNotContain(id);
    }

    private JsonNode summary(JsonNode created, boolean mine, boolean shared) {
        return ((ObjectNode) created.deepCopy()).put("mine", mine).put("shared", shared);
    }

    private JsonNode assertDetail(String token, String path, JsonNode expected) {
        var detail = get(path, token);
        var expectedDetail = (ObjectNode) expected.deepCopy();
        expectedDetail.set("members", members);
        assertThat(detail).isEqualTo(expectedDetail);
        return detail.get("members");
    }

    private Map<String, Object> payload() {
        return Map.of("name", "공통 구성", "members", members);
    }

    private JsonNode create() {
        var created = data(request(POST, BASE, owner, payload()), 201);
        assertThat(created.propertyNames()).containsExactlyInAnyOrder(
                "id", "name", "ownerName", "mine", "shared", "createdAt", "memberCount");
        assertThat(created.get("id").isString()).isTrue();
        assertThat(created.get("id").asString()).isNotBlank();
        assertThat(created.get("name").asString()).isEqualTo("공통 구성");
        assertThat(created.get("ownerName").asString()).isEqualTo("세션 테스트 1");
        assertThat(created.get("createdAt").asString()).isNotBlank();
        assertThat(created.get("mine")).isEqualTo(mapper.getNodeFactory().booleanNode(true));
        assertThat(created.get("shared")).isEqualTo(mapper.getNodeFactory().booleanNode(false));
        assertThat(created.get("memberCount").asInt()).isEqualTo(members.size());
        return created;
    }

    private JsonNode list(String token, String scope) {
        return get(BASE + "?scope=" + scope, token);
    }

    private void denied(HttpMethod method, String path, String token) {
        request(method, path, token, null).expectStatus().value(status -> assertThat(status).isIn(403, 404));
    }

    private void mutate(HttpMethod method, String path) {
        request(method, path, owner, null).expectStatus().isNoContent().expectBody().isEmpty();
    }

    private JsonNode get(String path, String token) {
        return data(request(GET, path, token, null), 200);
    }

    private JsonNode data(WebTestClient.ResponseSpec response, int status) {
        return response.expectStatus().isEqualTo(status).expectBody(JsonNode.class)
                .returnResult().getResponseBody().get("data");
    }

    private WebTestClient.ResponseSpec request(HttpMethod method, String path, String token, Object body) {
        var request = http.method(method).uri(path);
        if (token != null) request.headers(headers -> headers.setBearerAuth(token));
        if (!method.equals(GET)) {
            var csrf = http.get().uri("/api/user/csrf").exchange().expectStatus().isOk()
                    .expectBody(JsonNode.class).returnResult();
            var data = csrf.getResponseBody().get("data");
            request.cookie("XSRF-TOKEN", csrf.getResponseCookies().getFirst("XSRF-TOKEN").getValue())
                    .header(data.get("headerName").asString(), data.get("token").asString());
        }
        return body == null ? request.exchange() : request.bodyValue(body).exchange();
    }
}
