package com.ptssam.backendapi.domain.aistate;

import static org.assertj.core.api.Assertions.assertThat;

import com.ptssam.backendapi.support.TestHttp;
import java.time.Duration;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.http.MediaType;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.TestPropertySource;
import org.springframework.test.web.reactive.server.WebTestClient;

@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT, properties = {
        "app.dev-seed.enabled=false", "app.document-jobs.callback-token=ai-state-test",
        "app.file-embedding.index.enabled=false"
})
@ActiveProfiles({"local", "test"})
@TestPropertySource("classpath:application-test.properties")
@DisplayName("[내부 API] AI 상태 저장소")
class AiStateIntegrationTest {
    private static final String TOKEN = "ai-state-test";
    private static final String ONE = "/api/internal/ai-states/{namespace}/{key}";
    private static final String LIST = "/api/internal/ai-states/{namespace}";
    private static final String NS = "test_ns";
    private static final Duration WAIT = Duration.ofSeconds(12);

    @LocalServerPort int port;
    @Autowired DatabaseClient db;

    @AfterEach
    void cleanUp() {
        db.sql("DELETE FROM ai_states WHERE namespace LIKE 'test_%'").then().block(WAIT);
    }

    private WebTestClient http() {
        return TestHttp.client(port, WAIT);
    }

    private WebTestClient.ResponseSpec put(String key, Map<String, Object> request) {
        return http().put().uri(ONE, NS, key).header("Authorization", "Bearer " + TOKEN)
                .contentType(MediaType.APPLICATION_JSON).bodyValue(request).exchange();
    }

    @Test
    @DisplayName("서비스 토큰이 없거나 틀리면 401")
    void requiresServiceToken() {
        http().get().uri(ONE, NS, "k").exchange().expectStatus().isUnauthorized();
        http().get().uri(ONE, NS, "k").header("Authorization", "Bearer nope").exchange().expectStatus().isUnauthorized();
        http().put().uri(ONE, NS, "k").contentType(MediaType.APPLICATION_JSON)
                .bodyValue(Map.of("body", Map.of())).exchange().expectStatus().isUnauthorized();
        http().delete().uri(ONE, NS, "k").exchange().expectStatus().isUnauthorized();
    }

    @Test
    @DisplayName("저장한 JSON 을 그대로 돌려주고, 덮어쓰면 버전이 오른다")
    void upsertAndGet() {
        put("project:42", Map.of("tag", "linked", "body", Map.of("pocProjectId", "abc", "n", 3, "list", List.of(1, 2))))
                .expectStatus().isOk().expectBody()
                .jsonPath("$.data.version").isEqualTo(1).jsonPath("$.data.created").isEqualTo(true);
        http().get().uri(ONE, NS, "project:42").header("Authorization", "Bearer " + TOKEN).exchange()
                .expectStatus().isOk().expectHeader().cacheControl(org.springframework.http.CacheControl.noStore())
                .expectBody()
                .jsonPath("$.data.key").isEqualTo("project:42")
                .jsonPath("$.data.tag").isEqualTo("linked")
                .jsonPath("$.data.body.pocProjectId").isEqualTo("abc")
                .jsonPath("$.data.body.list[1]").isEqualTo(2)
                .jsonPath("$.data.version").isEqualTo(1);
        put("project:42", Map.of("body", Map.of("pocProjectId", "def"))).expectStatus().isOk().expectBody()
                .jsonPath("$.data.version").isEqualTo(2).jsonPath("$.data.created").isEqualTo(false);
        http().get().uri(ONE, NS, "project:42").header("Authorization", "Bearer " + TOKEN).exchange()
                .expectBody().jsonPath("$.data.tag").doesNotExist().jsonPath("$.data.body.pocProjectId").isEqualTo("def");
    }

    @Test
    @DisplayName("expectedVersion: 0 은 없을 때만 만들고, n 은 버전이 맞을 때만 바꾼다. 아니면 409")
    void optimisticWrites() {
        put("job:1", Map.of("body", Map.of("s", "QUEUED"), "expectedVersion", 0)).expectStatus().isOk();
        put("job:1", Map.of("body", Map.of("s", "QUEUED"), "expectedVersion", 0)).expectStatus().isEqualTo(409);
        put("job:1", Map.of("body", Map.of("s", "RUNNING"), "expectedVersion", 1)).expectStatus().isOk()
                .expectBody().jsonPath("$.data.version").isEqualTo(2);
        put("job:1", Map.of("body", Map.of("s", "STALE"), "expectedVersion", 1)).expectStatus().isEqualTo(409);
        put("job:missing", Map.of("body", Map.of(), "expectedVersion", 3)).expectStatus().isEqualTo(409);
        http().get().uri(ONE, NS, "job:1").header("Authorization", "Bearer " + TOKEN).exchange()
                .expectBody().jsonPath("$.data.body.s").isEqualTo("RUNNING");
    }

    @Test
    @DisplayName("없는 키는 404, 삭제는 여러 번 해도 204")
    void missingAndDelete() {
        http().get().uri(ONE, NS, "none").header("Authorization", "Bearer " + TOKEN).exchange().expectStatus().isNotFound();
        put("gone", Map.of("body", Map.of("a", 1))).expectStatus().isOk();
        for (int i = 0; i < 2; i++) {
            http().delete().uri(ONE, NS, "gone").header("Authorization", "Bearer " + TOKEN).exchange()
                    .expectStatus().isNoContent();
        }
        http().get().uri(ONE, NS, "gone").header("Authorization", "Bearer " + TOKEN).exchange().expectStatus().isNotFound();
    }

    @Test
    @DisplayName("목록은 key 순서, prefix·tag 로 거르고, after 로 페이지를 넘긴다")
    void listByPrefixTagAndPage() {
        for (String key : List.of("job:a", "job:b", "job:c", "map:x")) {
            put(key, Map.of("tag", key.equals("job:b") ? "DONE" : "RUNNING", "body", Map.of("k", key))).expectStatus().isOk();
        }
        http().get().uri(b -> b.path(LIST).queryParam("prefix", "job:").queryParam("limit", 2).build(NS))
                .header("Authorization", "Bearer " + TOKEN).exchange().expectStatus().isOk().expectBody()
                .jsonPath("$.data.items.length()").isEqualTo(2)
                .jsonPath("$.data.items[0].key").isEqualTo("job:a")
                .jsonPath("$.data.items[1].key").isEqualTo("job:b")
                .jsonPath("$.data.next").isEqualTo("job:b");
        http().get().uri(b -> b.path(LIST).queryParam("prefix", "job:").queryParam("after", "job:b").build(NS))
                .header("Authorization", "Bearer " + TOKEN).exchange().expectBody()
                .jsonPath("$.data.items.length()").isEqualTo(1)
                .jsonPath("$.data.items[0].key").isEqualTo("job:c")
                .jsonPath("$.data.next").doesNotExist();
        http().get().uri(b -> b.path(LIST).queryParam("tag", "RUNNING").build(NS))
                .header("Authorization", "Bearer " + TOKEN).exchange().expectBody()
                .jsonPath("$.data.items.length()").isEqualTo(3)
                .jsonPath("$.data.items[2].key").isEqualTo("map:x");
    }

    @Test
    @DisplayName("namespace·key·limit 형식이 잘못되면 400")
    void rejectsBadInput() {
        http().get().uri(ONE, "Bad-NS", "k").header("Authorization", "Bearer " + TOKEN).exchange().expectStatus().isBadRequest();
        http().get().uri(ONE, NS, "has space").header("Authorization", "Bearer " + TOKEN).exchange().expectStatus().isBadRequest();
        put("k", Map.of("tag", "x")).expectStatus().isBadRequest();
        http().get().uri(b -> b.path(LIST).queryParam("limit", 501).build(NS))
                .header("Authorization", "Bearer " + TOKEN).exchange().expectStatus().isBadRequest();
        Long rows = db.sql("SELECT count(*) FROM ai_states WHERE namespace = :ns").bind("ns", NS)
                .mapValue(Long.class).one().block(WAIT);
        assertThat(rows).isZero();
    }
}
