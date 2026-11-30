package com.ptssam.backendapi.domain.personas;

import com.ptssam.backendapi.support.TestHttp;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.TestPropertySource;

import java.time.Duration;
import java.util.List;
import java.util.Map;

@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT, properties = {
        "app.document-jobs.initial-draft.require-job-id=true",
        "app.document-jobs.callback-token=required-draft-job-test"
})
@ActiveProfiles({"local", "test"})
@TestPropertySource("classpath:application-test.properties")
@DisplayName("[내부통신] 개발 환경 최초 위원 콜백 · 작업 ID 필수")
class RequiredInitialDraftJobIdIntegrationTest {
    private static final Duration TIMEOUT = Duration.ofSeconds(10);

    @Autowired DatabaseClient db;
    @LocalServerPort int port;

    @Test
    @DisplayName("새 프로젝트에 아직 초안 작업이 없어도 작업 ID 없는 콜백은 거절한다")
    void rejectsUnscopedCallbackBeforeDraftJobExists() {
        long project = db.sql("""
                WITH owner AS (
                    INSERT INTO users (email, password, name)
                    VALUES ('draft-job-required@example.invalid', 'unused', '테스트 사용자') RETURNING id
                )
                INSERT INTO projects (user_id, title) SELECT id, '초기화 후' FROM owner RETURNING id
                """).mapValue(Long.class).one().block(TIMEOUT);

        TestHttp.client(port, TIMEOUT).post().uri("/api/internal/project/{projectId}/personas/initial", project)
                .headers(headers -> headers.setBearerAuth("required-draft-job-test"))
                .bodyValue(Map.of("personas", List.of()))
                .exchange().expectStatus().isEqualTo(409);
    }
}
