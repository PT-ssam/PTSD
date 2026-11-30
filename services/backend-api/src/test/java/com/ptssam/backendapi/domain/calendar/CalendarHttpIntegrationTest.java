package com.ptssam.backendapi.domain.calendar;

import com.ptssam.backendapi.global.security.JwtService;
import com.ptssam.backendapi.support.TestHttp;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.TestPropertySource;
import org.springframework.test.web.reactive.server.WebTestClient;

import java.time.Duration;
import java.time.OffsetDateTime;
import java.util.UUID;

@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT,
        properties = {"aws.s3.enabled=false", "app.dev-seed.enabled=false"})
@ActiveProfiles({"local", "test"})
@TestPropertySource("classpath:application-test.properties")
@DisplayName("[API] 일정 · 월별 발표 예정일 조회")
class CalendarHttpIntegrationTest {
    private static final Duration TIMEOUT = Duration.ofSeconds(10);

    @LocalServerPort int port;
    @Autowired DatabaseClient database;
    @Autowired JwtService jwt;

    private WebTestClient client;
    private long owner;
    private long other;

    @BeforeEach
    void setUp() {
        client = TestHttp.client(port, TIMEOUT);
        owner = createUser();
        other = createUser();
    }

    @AfterEach
    void cleanUp() {
        database.sql("DELETE FROM projects WHERE user_id IN (:owner, :other)")
                .bind("owner", owner).bind("other", other).then()
                .then(database.sql("DELETE FROM users WHERE id IN (:owner, :other)")
                        .bind("owner", owner).bind("other", other).then())
                .block(TIMEOUT);
    }

    @Test
    @DisplayName("내 프로젝트 발표일을 한국 날짜 기준 달에 넣고, 빈 달도 키로 돌려준다")
    void groupsPresentationsByKoreanMonth() {
        // 2026-10-31T16:00Z = 한국 11월 1일 01시 → 11월
        long boundary = project(owner, "경계", "2026-10-31T16:00:00Z", false);
        long november = project(owner, "11월 발표", "2026-11-20T03:00:00Z", false);
        project(owner, "삭제된 제안", "2026-11-21T03:00:00Z", true);
        project(other, "다른 사람", "2026-11-22T03:00:00Z", false);
        project(owner, "범위 밖", "2027-01-05T03:00:00Z", false);
        project(owner, "발표일 없음", null, false);

        client.get().uri("/api/calendar?from=2026-10&to=2026-12")
                .headers(h -> h.setBearerAuth(jwt.createAccessToken(owner, 0)))
                .exchange().expectStatus().isOk().expectBody()
                .jsonPath("$.data['2026-10'].length()").isEqualTo(0)
                .jsonPath("$.data['2026-12'].length()").isEqualTo(0)
                .jsonPath("$.data['2026-11'].length()").isEqualTo(2)
                .jsonPath("$.data['2026-11'][0].id").isEqualTo("pres-" + boundary)
                .jsonPath("$.data['2026-11'][0].start").isEqualTo("2026-11-01")
                .jsonPath("$.data['2026-11'][0].end").isEqualTo("2026-11-01")
                .jsonPath("$.data['2026-11'][0].kind").isEqualTo("pres")
                .jsonPath("$.data['2026-11'][0].allDay").isEqualTo(true)
                .jsonPath("$.data['2026-11'][1].projectId").isEqualTo(Long.toString(november))
                .jsonPath("$.data['2026-11'][1].title").isEqualTo("11월 발표 발표")
                .jsonPath("$.data['2026-11'][1].start").isEqualTo("2026-11-20");
    }

    @ParameterizedTest(name = "from={0}, to={1}")
    @CsvSource({"2026-9,2026-10", "2026-13,2026-12", "2026-12,2026-11", "2025-01,2027-01"})
    @DisplayName("형식이 틀렸거나 거꾸로 되었거나 24개월을 넘으면 400을 반환한다")
    void rejectsInvalidRange(String from, String to) {
        client.get().uri("/api/calendar?from={from}&to={to}", from, to)
                .headers(h -> h.setBearerAuth(jwt.createAccessToken(owner, 0)))
                .exchange().expectStatus().isBadRequest();
    }

    @Test
    @DisplayName("인증 없이 요청하면 401을 반환한다")
    void requiresAuthentication() {
        client.get().uri("/api/calendar?from=2026-10&to=2026-12").exchange().expectStatus().isUnauthorized();
    }

    private long createUser() {
        return database.sql("INSERT INTO users (email, password, name) VALUES (:email, 'unused', 'Owner') RETURNING id")
                .bind("email", UUID.randomUUID() + "@example.invalid").mapValue(Long.class).one().block(TIMEOUT);
    }

    private long project(long user, String title, String presentationAt, boolean deleted) {
        var spec = database.sql("""
                        INSERT INTO projects (user_id, title, presentation_at, deleted_at)
                        VALUES (:user, :title, :at, CASE WHEN :deleted THEN CURRENT_TIMESTAMP END)
                        RETURNING id
                        """)
                .bind("user", user).bind("title", title).bind("deleted", deleted);
        spec = presentationAt == null ? spec.bindNull("at", OffsetDateTime.class)
                : spec.bind("at", OffsetDateTime.parse(presentationAt));
        return spec.mapValue(Long.class).one().block(TIMEOUT);
    }
}
