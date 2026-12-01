package com.ptssam.backendapi.domain.fielddata;

import com.ptssam.backendapi.domain.personas.repository.PersonaDispatchRepository;
import com.ptssam.backendapi.global.security.JwtService;
import com.ptssam.backendapi.support.TestHttp;
import org.junit.jupiter.api.BeforeEach;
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

import java.time.Duration;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;

import static org.assertj.core.api.Assertions.assertThat;

@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT, properties = {
        "spring.sql.init.data-locations=classpath:db/local/session-seed.sql,classpath:fixtures/session-personas.sql",
        "app.document-jobs.callback-token=field-search-service-token-for-test"
})
@ActiveProfiles({"local", "test"})
@TestPropertySource("classpath:application-test.properties")
@DisplayName("[API] 현장데이터 · 내부 벡터 검색")
class FieldDataSearchIntegrationTest {
    private static final Duration TIMEOUT = Duration.ofSeconds(10);
    private static final String TOKEN = "field-search-service-token-for-test";
    private static final String MODEL = "BAAI/bge-m3";
    private static final List<Float> QUERY = vector(1, 0);

    @Autowired private DatabaseClient db;
    @Autowired private JwtService jwt;
    @Autowired private PersonaDispatchRepository dispatchRepository;
    @LocalServerPort private int port;
    private WebTestClient client;
    private UUID jobId;
    private long ownerId;
    private long personaId;
    private long fieldId;

    @BeforeEach
    void prepare() {
        client = TestHttp.client(port, TIMEOUT);
        ownerId = number("SELECT user_id FROM projects WHERE id = 1");
        personaId = db.sql("UPDATE personas SET prompt = NULL WHERE name = '위원-3-TECHNOLOGY' RETURNING persona_id")
                .mapValue(Long.class).one().block(TIMEOUT);
        fieldId = number("SELECT persona_field_id FROM personas WHERE name = '위원-3-TECHNOLOGY'");
        jobId = db.sql("""
                UPDATE persona_generation_jobs SET status = 'DISPATCHED', attempt_no = 2, dispatch_attempts = 1,
                                                   completed_at = NULL, base_prompt_version = NULL,
                                                   dispatch_rejection_retry_at = NULL, next_dispatch_at = now()
                WHERE persona_set_id = 3 RETURNING persona_generation_job_id
                """).mapValue(UUID.class).one().block(TIMEOUT);
        db.sql("DELETE FROM field_data_qa_items").fetch().rowsUpdated().block(TIMEOUT);
        db.sql("DELETE FROM field_data").fetch().rowsUpdated().block(TIMEOUT);
    }

    @Test
    @DisplayName("같은 프로젝트에서 세 건, 그 외 출처에서 두 건을 찾아 유사도와 질문 근거를 반환한다")
    void ranksOwnedQuestionsByOrigin() {
        long same = data(ownerId, 1L);
        long first = question(same, fieldId, "같은 프로젝트 첫 질문", QUERY, MODEL);
        question(same, fieldId, "같은 유사도", QUERY, MODEL);
        question(same, fieldId, "같은 프로젝트 세 번째", vector(8, 6), MODEL);
        question(same, fieldId, "같은 프로젝트 순위 밖", vector(0, 1), MODEL);

        long otherProject = db.sql("INSERT INTO projects (user_id, title) VALUES (:owner, '다른 출처') RETURNING id")
                .bind("owner", ownerId).mapValue(Long.class).one().block(TIMEOUT);
        question(data(ownerId, otherProject), fieldId, "내 다른 프로젝트", QUERY, MODEL);
        question(data(ownerId, null), fieldId, "출처 없는 내 질문", vector(8, 6), MODEL);
        question(data(ownerId, null), fieldId, "그 외 출처 순위 밖", vector(0, 1), MODEL);

        long deleted = data(ownerId, 1L);
        question(deleted, fieldId, "삭제 자료", QUERY, MODEL);
        db.sql("UPDATE field_data SET deleted_at = now() WHERE id = :id")
                .bind("id", deleted).fetch().rowsUpdated().block(TIMEOUT);
        question(data(number("SELECT user_id FROM projects WHERE id = 2"), 2L), fieldId, "다른 사람 자료", QUERY, MODEL);
        question(same, number("SELECT persona_field_id FROM persona_fields WHERE code = 'FINANCE'"), "다른 분야", QUERY, MODEL);
        question(same, fieldId, "다른 모델", QUERY, "another-model");
        question(same, fieldId, "영벡터", vector(0, 0), MODEL);

        search(jobId, TOKEN, body(2, personaId, MODEL, QUERY)).expectStatus().isOk()
                .expectHeader().valueEquals("Cache-Control", "no-store")
                .expectBody()
                .jsonPath("$.data.items.length()").isEqualTo(5)
                .jsonPath("$.data.items[0].fieldQuestionId").isEqualTo(Long.toString(first))
                .jsonPath("$.data.items[0].fieldDataId").isEqualTo(Long.toString(same))
                .jsonPath("$.data.items[0].fieldCode").isEqualTo("TECHNOLOGY")
                .jsonPath("$.data.items[0].projectId").isEqualTo("1")
                .jsonPath("$.data.items[0].text").isEqualTo("같은 프로젝트 첫 질문")
                .jsonPath("$.data.items[0].answer").isEqualTo("현장 답변")
                .jsonPath("$.data.items[0].sourceType").isEqualTo("REVIEW")
                .jsonPath("$.data.items[0].askedAt").isEqualTo("2026-11-20")
                .jsonPath("$.data.items[0].score").isEqualTo(1.0)
                .jsonPath("$.data.items[1].text").isEqualTo("같은 유사도")
                .jsonPath("$.data.items[2].text").isEqualTo("같은 프로젝트 세 번째")
                .jsonPath("$.data.items[2].sameProject").isEqualTo(true)
                .jsonPath("$.data.items[3].text").isEqualTo("내 다른 프로젝트")
                .jsonPath("$.data.items[3].projectId").isEqualTo(Long.toString(otherProject))
                .jsonPath("$.data.items[4].text").isEqualTo("출처 없는 내 질문")
                .jsonPath("$.data.items[4].sameProject").isEqualTo(false)
                .jsonPath("$.data.items[4].projectId").doesNotExist();
    }

    @Test
    @DisplayName("전송을 시작한 대기 작업은 검색할 수 있고 자료가 없으면 빈 목록을 반환한다")
    void returnsEmptyForActiveJob() {
        changeJob("status = 'PENDING'");
        search(jobId, TOKEN, body(2, personaId, MODEL, QUERY)).expectStatus().isOk()
                .expectBody().jsonPath("$.data.items").isEmpty();
    }

    @Test
    @DisplayName("이전 시도와 다른 구성의 위원, 재사용 위원, 미전송·완료 작업은 검색을 거절한다")
    void rejectsRequestsOutsideTheActiveJob() {
        search(jobId, TOKEN, body(1, personaId, MODEL, QUERY)).expectStatus().isNotFound();
        // 같은 프로젝트·분야에 프롬프트가 없어도 현재 구성에 속하지 않으면 거절해야 한다.
        long otherPersona = number("UPDATE personas SET prompt = NULL WHERE name = '위원-1-TECHNOLOGY' RETURNING persona_id");
        long reusedPersona = number("SELECT persona_id FROM personas WHERE name = '위원-3-FINANCE'");
        search(jobId, TOKEN, body(2, otherPersona, MODEL, QUERY)).expectStatus().isNotFound();
        search(jobId, TOKEN, body(2, reusedPersona, MODEL, QUERY)).expectStatus().isNotFound();
        changeJob("status = 'PENDING', dispatch_attempts = 0");
        search(jobId, TOKEN, body(2, personaId, MODEL, QUERY)).expectStatus().isNotFound();
        changeJob("status = 'SUCCEEDED', dispatch_attempts = 1, completed_at = now()");
        search(jobId, TOKEN, body(2, personaId, MODEL, QUERY)).expectStatus().isNotFound();
    }

    @Test
    @DisplayName("전송 거절을 기록하면 실패 상태 반영 전에도 현장 질문을 조회할 수 없다")
    void rejectsJobAfterDispatchRejection() {
        changeJob("status = 'PENDING'");
        question(data(ownerId, 1L), fieldId, "전송 거절 전에는 검색되는 질문", QUERY, MODEL);
        var request = body(2, personaId, MODEL, QUERY);
        search(jobId, TOKEN, request).expectStatus().isOk()
                .expectBody().jsonPath("$.data.items.length()").isEqualTo(1);

        var claim = new PersonaDispatchRepository.Claim(jobId, 2, 1, "{}");
        assertThat(dispatchRepository.recordRejection(claim).block(TIMEOUT)).isTrue();

        search(jobId, TOKEN, request).expectStatus().isNotFound();
    }

    @Test
    @DisplayName("서비스 토큰이 없거나 일반 사용자 토큰이면 내부 검색을 거절한다")
    void requiresServiceToken() {
        var request = body(2, personaId, MODEL, QUERY);
        search(jobId, null, request).expectStatus().isUnauthorized();
        search(jobId, "invalid", request).expectStatus().isUnauthorized();
        search(jobId, jwt.createAccessToken(ownerId, 0), request).expectStatus().isUnauthorized();
    }

    @Test
    @DisplayName("다른 임베딩 모델, 잘못된 벡터 차원과 영벡터는 거절한다")
    void rejectsInvalidEmbedding() {
        search(jobId, TOKEN, body(2, personaId, "another-model", QUERY)).expectStatus().isBadRequest();
        search(jobId, TOKEN, body(2, personaId, MODEL, List.of(1f))).expectStatus().isBadRequest();
        search(jobId, TOKEN, body(2, personaId, MODEL, vector(0, 0))).expectStatus().isBadRequest();
        var missingVector = new HashMap<>(body(2, personaId, MODEL, QUERY));
        missingVector.remove("queryEmbedding");
        search(jobId, TOKEN, missingVector).expectStatus().isBadRequest();
        search(jobId, TOKEN, body(0, personaId, MODEL, QUERY)).expectStatus().isBadRequest();
        search(jobId, TOKEN, body(2, 0, MODEL, QUERY)).expectStatus().isBadRequest();
    }

    private WebTestClient.ResponseSpec search(UUID job, String token, Map<String, Object> body) {
        var request = client.post().uri("/api/internal/persona-generation-jobs/{jobId}/field-data/search", job)
                .contentType(MediaType.APPLICATION_JSON);
        if (token != null) request.headers(headers -> headers.setBearerAuth(token));
        return request.bodyValue(body).exchange();
    }

    private static Map<String, Object> body(int attempt, long persona, String model, List<Float> vector) {
        return Map.of("attemptNo", attempt, "personaId", Long.toString(persona), "model", model, "queryEmbedding", vector);
    }

    private long number(String sql) {
        return db.sql(sql).mapValue(Long.class).one().block(TIMEOUT);
    }

    private void changeJob(String assignment) {
        db.sql("UPDATE persona_generation_jobs SET " + assignment + " WHERE persona_generation_job_id = :id")
                .bind("id", jobId).fetch().rowsUpdated().block(TIMEOUT);
    }

    private long data(long user, Long project) {
        var statement = db.sql("INSERT INTO field_data (user_id, source_project_id, title) VALUES (:user, :project, '현장 자료') RETURNING id")
                .bind("user", user);
        return (project == null ? statement.bindNull("project", Long.class) : statement.bind("project", project))
                .mapValue(Long.class).one().block(TIMEOUT);
    }

    private long question(long data, long field, String text, List<Float> vector, String model) {
        return db.sql("""
                INSERT INTO field_data_qa_items (field_data_id, persona_field_id, question_text, answer_text,
                                                source_type, asked_at, embedding_model, embedding)
                VALUES (:data, :field, :text, '현장 답변', 'REVIEW', DATE '2026-11-20', :model, CAST(:vector AS public.vector))
                RETURNING id
                """).bind("data", data).bind("field", field).bind("text", text)
                .bind("model", model).bind("vector", vector.toString()).mapValue(Long.class).one().block(TIMEOUT);
    }

    private static List<Float> vector(float x, float y) {
        var values = new ArrayList<>(Collections.nCopies(1024, 0f));
        values.set(0, x);
        values.set(1, y);
        return values;
    }
}
