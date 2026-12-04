package com.ptssam.backendapi.domain.sessions;

import com.ptssam.backendapi.domain.sessions.service.SessionService;
import com.ptssam.backendapi.global.security.JwtService;
import com.ptssam.backendapi.support.TestHttp;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.TestPropertySource;
import org.springframework.test.web.reactive.server.WebTestClient;
import org.springframework.web.server.ResponseStatusException;

import java.time.Duration;
import java.util.List;
import java.util.Map;
import java.util.UUID;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT, properties = {
        "spring.sql.init.data-locations=classpath:db/local/session-seed.sql",
        "app.document-jobs.callback-token=test-session-report"
})
@ActiveProfiles({"local", "test"})
@TestPropertySource("classpath:application-test.properties")
@DisplayName("[API] 세션 평가 상태·보고서 조회")
class SessionReportIntegrationTest {
    private static final Duration TIMEOUT = Duration.ofSeconds(10);
    private static final String PATH = "/api/sessions/{sessionId}/report";
    private static final String CALLBACK_PATH = "/api/internal/evaluation-jobs/{jobId}/result";
    private static final String CALLBACK_TOKEN = "test-session-report";

    @Autowired DatabaseClient database;
    @Autowired JwtService jwt;
    @Autowired SessionService sessionService;
    @LocalServerPort int port;
    private WebTestClient http;

    @BeforeEach
    void setUp() {
        http = TestHttp.client(port, TIMEOUT);
    }

    @Test
    @DisplayName("작업이 접수되기 전과 후 모두 평가 중 상태만 반환한다")
    void returnsEvaluationInProgressBeforeAndAfterDispatch() {
        long sessionId = session("EVALUATING");
        UUID jobId = job(sessionId, "PENDING");
        assertInProgress(sessionId);
        database.sql("UPDATE evaluation_jobs SET status = 'DISPATCHED' WHERE job_id = :id")
                .bind("id", jobId).fetch().rowsUpdated().block(TIMEOUT);
        assertInProgress(sessionId);
    }

    @Test
    @DisplayName("같은 URL을 조회하면 성공 콜백 전에는 평가 중, 후에는 보고서를 반환하고 둘 다 캐시하지 않는다")
    void returnsSavedReportAfterCallback() {
        long sessionId = session("EVALUATING");
        UUID jobId = job(sessionId, "DISPATCHED");
        assertInProgress(sessionId);
        completeReport(sessionId, jobId);

        get(sessionId, owner(1)).expectStatus().isOk().expectHeader().valueEquals(HttpHeaders.CACHE_CONTROL, "no-store")
                .expectBody()
                .jsonPath("$.data.sessionId").isEqualTo(Long.toString(sessionId))
                .jsonPath("$.data.status").isEqualTo("EVALUATED")
                .jsonPath("$.data.progressPercent").isEqualTo(100)
                .jsonPath("$.data.reportVersion").isEqualTo("ptssam.report/v1")
                .jsonPath("$.data.report.sessionId").isEqualTo(Long.toString(sessionId))
                .jsonPath("$.data.report.questions[0].questionRef").isEqualTo("q1")
                .jsonPath("$.data.errorCode").isEmpty();
    }

    @Test
    @DisplayName("보고서 조회는 현재 평가 시도의 진행률만 반환한다")
    void returnsOnlyCurrentAttemptProgress() {
        long sessionId = session("EVALUATING");
        UUID jobId = job(sessionId, "DISPATCHED");
        database.sql("""
                UPDATE evaluation_jobs SET progress_attempt_no = attempt_no, progress_percent = 62 WHERE job_id = :jobId
                """).bind("jobId", jobId).fetch().rowsUpdated().block(TIMEOUT);
        get(sessionId, owner(1)).expectStatus().isOk().expectBody()
                .jsonPath("$.data.status").isEqualTo("EVALUATING")
                .jsonPath("$.data.progressPercent").isEqualTo(62);

        database.sql("UPDATE evaluation_jobs SET attempt_no = attempt_no + 1 WHERE job_id = :jobId")
                .bind("jobId", jobId).fetch().rowsUpdated().block(TIMEOUT);
        get(sessionId, owner(1)).expectStatus().isOk().expectBody()
                .jsonPath("$.data.progressPercent").isEmpty();
    }

    @Test
    @DisplayName("실패 콜백 뒤 평가 실패 상태와 오류 코드만 반환한다")
    void returnsFailureWithoutReport() {
        long sessionId = session("EVALUATING");
        callback(job(sessionId, "DISPATCHED"), Map.of("attemptNo", 1, "status", "FAILED", "errorCode", "TIMEOUT"));

        get(sessionId, owner(1)).expectStatus().isOk().expectBody()
                .jsonPath("$.data.status").isEqualTo("EVALUATION_FAILED")
                .jsonPath("$.data.errorCode").isEqualTo("TIMEOUT")
                .jsonPath("$.data.reportVersion").isEmpty()
                .jsonPath("$.data.report").isEmpty();
    }

    @Test
    @DisplayName("미인증은 401, 타인·삭제 프로젝트·없는 회차는 404로 처리한다")
    void enforcesOwnershipAndProjectVisibility() {
        long sessionId = session("EVALUATING");
        job(sessionId, "PENDING");
        long owner = owner(1);

        http.get().uri(PATH, sessionId).exchange().expectStatus().isUnauthorized();
        get(sessionId, owner(2)).expectStatus().isNotFound();
        get(Long.MAX_VALUE, owner).expectStatus().isNotFound();
        database.sql("UPDATE projects SET deleted_at = now() WHERE id = 1").fetch().rowsUpdated().block(TIMEOUT);
        try {
            get(sessionId, owner).expectStatus().isNotFound();
        } finally {
            database.sql("UPDATE projects SET deleted_at = NULL WHERE id = 1").fetch().rowsUpdated().block(TIMEOUT);
        }
    }

    @Test
    @DisplayName("평가 작업이 없는 종료 회차와 보고서가 없는 완료 회차는 409다")
    void rejectsSessionsThatHaveNoReportAvailable() {
        long owner = owner(1);
        get(session("ENDED"), owner).expectStatus().isEqualTo(409);
        get(session("EVALUATED"), owner).expectStatus().isEqualTo(409);
        get(session("EVALUATING"), owner).expectStatus().isEqualTo(409);
    }

    @Test
    @DisplayName("인증 버전이 바뀌면 이전 JWT는 401이고 새 JWT로는 같은 보고서를 조회한다")
    void rejectsRevokedTokenAndAllowsCurrentToken() {
        long sessionId = session("EVALUATING");
        completeReport(sessionId, job(sessionId, "DISPATCHED"));
        long owner = owner(1);
        var oldToken = jwt.createAccessToken(owner, 0);
        get(sessionId, oldToken).expectStatus().isOk();
        updateAuthVersion(owner, 1);
        try {
            get(sessionId, oldToken).expectStatus().isUnauthorized();
            assertThatThrownBy(() -> sessionService.findReport(sessionId, owner, 0).block(TIMEOUT))
                    .isInstanceOfSatisfying(ResponseStatusException.class,
                            error -> assertThat(error.getStatusCode()).isEqualTo(HttpStatus.NOT_FOUND));
            get(sessionId, jwt.createAccessToken(owner, 1)).expectStatus().isOk().expectBody()
                    .jsonPath("$.data.status").isEqualTo("EVALUATED")
                    .jsonPath("$.data.report.sessionId").isEqualTo(Long.toString(sessionId));
        } finally {
            updateAuthVersion(owner, 0);
        }
    }

    @Test
    @DisplayName("작업이 성공하지 않았으면 이미 존재하는 보고서도 반환하지 않는다")
    void doesNotExposeReportsWithoutSuccessfulJobs() {
        long reportedEarly = session("EVALUATING");
        job(reportedEarly, "PENDING");
        insertReport(reportedEarly);
        assertInProgress(reportedEarly);

        long evaluatedWithoutSuccess = session("EVALUATED");
        job(evaluatedWithoutSuccess, "DISPATCHED");
        insertReport(evaluatedWithoutSuccess);
        get(evaluatedWithoutSuccess, owner(1)).expectStatus().isEqualTo(409).expectBody()
                .jsonPath("$.data").isEmpty()
                .jsonPath("$.data.report").doesNotExist();
    }

    private void assertInProgress(long sessionId) {
        get(sessionId, owner(1)).expectStatus().isOk()
                .expectHeader().valueEquals(HttpHeaders.CACHE_CONTROL, "no-store").expectBody()
                .jsonPath("$.data.status").isEqualTo("EVALUATING")
                .jsonPath("$.data.report").isEmpty()
                .jsonPath("$.data.reportVersion").isEmpty()
                .jsonPath("$.data.errorCode").isEmpty();
    }

    private WebTestClient.ResponseSpec get(long sessionId, long userId) {
        return get(sessionId, jwt.createAccessToken(userId, 0));
    }

    private WebTestClient.ResponseSpec get(long sessionId, String token) {
        return http.get().uri(PATH, sessionId).headers(headers -> headers.setBearerAuth(token)).exchange();
    }

    private void completeReport(long sessionId, UUID jobId) {
        callback(jobId, Map.of("attemptNo", 1, "status", "SUCCEEDED", "reportVersion", "ptssam.report/v1",
                "report", Map.of("sessionId", Long.toString(sessionId),
                        "questions", List.of(Map.of("questionRef", "q1", "grade", "BLUE", "resolution", "RESOLVED")))));
    }

    private void callback(UUID jobId, Map<String, ?> result) {
        http.post().uri(CALLBACK_PATH, jobId).headers(headers -> headers.setBearerAuth(CALLBACK_TOKEN))
                .contentType(MediaType.APPLICATION_JSON).bodyValue(result)
                .exchange().expectStatus().isNoContent();
    }

    private long owner(long projectId) {
        return database.sql("SELECT user_id FROM projects WHERE id = :id").bind("id", projectId)
                .mapValue(Long.class).one().block(TIMEOUT);
    }

    private void updateAuthVersion(long userId, int revision) {
        database.sql("UPDATE users SET auth_version = :revision WHERE id = :id")
                .bind("revision", revision).bind("id", userId).fetch().rowsUpdated().block(TIMEOUT);
    }

    private void insertReport(long sessionId) {
        database.sql("""
                INSERT INTO session_reports (session_id, report_version, report)
                VALUES (:id, 'ptssam.report/v1', '{"questions":[]}')
                """).bind("id", sessionId).fetch().rowsUpdated().block(TIMEOUT);
    }

    private long session(String status) {
        return database.sql("""
                INSERT INTO sessions(project_id, user_id, status, started_at, ended_at)
                SELECT id, user_id, CAST(:status AS session_status), now(), now() FROM projects WHERE id = 1
                RETURNING id
                """).bind("status", status).mapValue(Long.class).one().block(TIMEOUT);
    }

    private UUID job(long sessionId, String status) {
        return database.sql("""
                INSERT INTO evaluation_jobs(session_id, status, dispatch_attempts, next_dispatch_at)
                VALUES (:id, CAST(:status AS evaluation_job_status), 1, now() + interval '1 day') RETURNING job_id
                """).bind("id", sessionId).bind("status", status).mapValue(UUID.class).one().block(TIMEOUT);
    }
}
