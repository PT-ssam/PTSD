package com.ptssam.backendapi.domain.sessions;

import com.ptssam.backendapi.domain.sessions.repository.EvaluationJobRepository;
import com.ptssam.backendapi.support.TestHttp;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.http.MediaType;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.TestPropertySource;
import org.springframework.transaction.ReactiveTransactionManager;
import org.springframework.transaction.reactive.TransactionalOperator;
import org.springframework.web.reactive.function.client.WebClient;
import reactor.core.publisher.Mono;
import reactor.core.publisher.Sinks;
import tools.jackson.databind.ObjectMapper;

import java.time.Duration;
import java.util.List;
import java.util.Map;
import java.util.UUID;

import static org.assertj.core.api.Assertions.assertThat;

@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT, properties = {
        "spring.sql.init.data-locations=classpath:db/local/session-seed.sql",
        "app.document-jobs.callback-token=test-evaluation-callback"
})
@ActiveProfiles({"local", "test"})
@TestPropertySource("classpath:application-test.properties")
@DisplayName("[내부통신] 평가 작업 · 결과 콜백")
class EvaluationJobResultIntegrationTest {
    private static final Duration TIMEOUT = Duration.ofSeconds(10);
    private static final String TOKEN = "test-evaluation-callback";
    private static final String PATH = "/api/internal/evaluation-jobs/{jobId}/result";
    private static final String VERSION = "ptssam.report/v1";

    @Autowired DatabaseClient database;
    @Autowired ObjectMapper mapper;
    @Autowired EvaluationJobRepository repository;
    @Autowired ReactiveTransactionManager transactionManager;
    @LocalServerPort int port;

    @Test
    @DisplayName("서비스 토큰이 없거나 다르면 거절하고 작업을 보존한다")
    void rejectsMissingOrWrongServiceToken() {
        var job = createJob(1, 1);
        var body = success(1, job.sessionId(), "보고서");

        assertThat(post(job.id(), body, null).block(TIMEOUT)).isEqualTo(401);
        assertThat(post(job.id(), body, "wrong-token").block(TIMEOUT)).isEqualTo(401);
        assertThat(state(job.id())).containsEntry("job_status", "PENDING").containsEntry("session_status", "EVALUATING");
        assertThat(reportCount(job.sessionId())).isZero();
    }

    @Test
    @DisplayName("202보다 먼저 온 성공 콜백도 256 KiB를 넘는 보고서를 빠짐없이 저장한다")
    void savesLargeResultBeforeDispatchAcceptance() {
        var job = createJob(1, 0);
        saveCheckpoint(job.sessionId());
        database.sql("UPDATE evaluation_jobs SET next_dispatch_at = now() WHERE job_id = :jobId")
                .bind("jobId", job.id()).fetch().rowsUpdated().block(TIMEOUT);
        var claim = repository.claimDue(1, 4, Duration.ofSeconds(15)).single().block(TIMEOUT);
        assertThat(claim).isNotNull();
        assertThat(claim.jobId()).isEqualTo(job.id());
        String detail = "보고서 근거 ".repeat(16_000);
        var result = success(1, job.sessionId(), detail);
        assertThat(mapper.writeValueAsBytes(result).length).isGreaterThan(256 * 1024);

        assertThat(post(job.id(), result, TOKEN).block(TIMEOUT)).isEqualTo(204);
        assertThat(repository.accept(claim, Duration.ofMinutes(1)).block(TIMEOUT)).isZero();

        assertThat(state(job.id())).containsEntry("job_status", "SUCCEEDED")
                .containsEntry("session_status", "EVALUATED").containsEntry("completed", true);
        var saved = database.sql("SELECT report_version, report::text AS report FROM session_reports WHERE session_id = :id")
                .bind("id", job.sessionId()).fetch().one().block(TIMEOUT);
        assertThat(saved).containsEntry("report_version", VERSION);
        assertThat(mapper.readTree((String) saved.get("report"))).isEqualTo(mapper.valueToTree(result.get("report")));
        assertThat(reportCount(job.sessionId())).isEqualTo(1);
        assertThat(hasCheckpoint(job.sessionId())).isFalse();
    }

    @Test
    @DisplayName("동일한 성공 콜백이 동시에 와도 한 건을 저장하고 다른 보고서는 거절한다")
    void serializesDuplicateResultsAndRejectsConflictingPayload() {
        var job = createJob(1, 1);
        var result = success(1, job.sessionId(), "원래 내용");

        var responses = Mono.zip(post(job.id(), result, TOKEN), post(job.id(), result, TOKEN)).block(TIMEOUT);

        assertThat(responses).isNotNull();
        assertThat(List.of(responses.getT1(), responses.getT2())).containsExactly(204, 204);
        assertThat(post(job.id(), success(1, job.sessionId(), "다른 내용"), TOKEN).block(TIMEOUT)).isEqualTo(409);
        assertThat(reportCount(job.sessionId())).isEqualTo(1);
    }

    @Test
    @DisplayName("상반된 결과가 동시에 오면 먼저 저장된 결과 한 건만 남긴다")
    void serializesSuccessAndFailureForTheSameAttempt() {
        var job = createJob(1, 1);
        saveCheckpoint(job.sessionId());
        var failure = Map.of("attemptNo", 1, "status", "FAILED", "errorCode", "TIMEOUT");
        var responses = Mono.zip(post(job.id(), success(1, job.sessionId(), "보고서"), TOKEN),
                post(job.id(), failure, TOKEN)).block(TIMEOUT);

        assertThat(responses).isNotNull();
        assertThat(List.of(responses.getT1(), responses.getT2())).containsExactlyInAnyOrder(204, 409);
        boolean successWon = responses.getT1() == 204;
        assertThat(state(job.id())).containsEntry("job_status", successWon ? "SUCCEEDED" : "FAILED")
                .containsEntry("session_status", successWon ? "EVALUATED" : "EVALUATION_FAILED")
                .containsEntry("completed", true);
        assertThat(reportCount(job.sessionId())).isEqualTo(successWon ? 1 : 0);
        assertThat(hasCheckpoint(job.sessionId())).isEqualTo(!successWon);
    }

    @Test
    @DisplayName("체크포인트 삭제 잠금이 풀리지 않으면 보고서와 작업·회차 상태도 되돌린다")
    void rollsBackResultWhenCheckpointCannotBeDeleted() {
        var job = createJob(1, 1);
        saveCheckpoint(job.sessionId());
        var result = success(1, job.sessionId(), "보고서");
        Sinks.Empty<Void> locked = Sinks.empty();
        Sinks.Empty<Void> release = Sinks.empty();
        var holding = TransactionalOperator.create(transactionManager).execute(tx ->
                database.sql("SELECT session_id FROM session_checkpoints WHERE session_id = :id FOR UPDATE")
                        .bind("id", job.sessionId()).mapValue(Long.class).one()
                        .doOnNext(id -> locked.tryEmitEmpty()).then(release.asMono())).then().toFuture();
        try {
            locked.asMono().block(TIMEOUT);
            assertThat(post(job.id(), result, TOKEN).block(TIMEOUT)).isEqualTo(503);
            assertThat(state(job.id())).containsEntry("job_status", "PENDING")
                    .containsEntry("session_status", "EVALUATING").containsEntry("completed", false);
            assertThat(reportCount(job.sessionId())).isZero();
            assertThat(hasCheckpoint(job.sessionId())).isTrue();
        } finally {
            release.tryEmitEmpty();
            Mono.fromFuture(holding).block(TIMEOUT);
        }
        assertThat(post(job.id(), result, TOKEN).block(TIMEOUT)).isEqualTo(204);
        assertThat(reportCount(job.sessionId())).isEqualTo(1);
        assertThat(hasCheckpoint(job.sessionId())).isFalse();
    }

    @Test
    @DisplayName("지원하지 않는 버전과 잘못된 질문 판정은 보고서 확정 전에 거절한다")
    void rejectsInvalidReportQuestionsAndUnsupportedVersion() {
        var job = createJob(1, 1);
        saveCheckpoint(job.sessionId());

        for (var questions : List.of(List.of(Map.of()), List.of(Map.of("questionRef", "q1", "grade", "GREEN",
                "resolution", "RESOLVED")), List.of(Map.of("questionRef", "q1", "grade", "BLUE",
                "resolution", "RESOLVED", "updateStatus", "hold")))) {
            assertThat(post(job.id(), success(job.sessionId(), VERSION, questions, ""), TOKEN).block(TIMEOUT)).isEqualTo(400);
        }
        assertThat(post(job.id(), success(job.sessionId(), "ptssam.report/v2", List.of(), ""), TOKEN)
                .block(TIMEOUT)).isEqualTo(400);
        assertThat(state(job.id())).containsEntry("job_status", "PENDING").containsEntry("session_status", "EVALUATING");
        assertThat(reportCount(job.sessionId())).isZero();
        assertThat(hasCheckpoint(job.sessionId())).isTrue();
        assertThat(post(job.id(), success(1, job.sessionId(), "유효한 보고서"), TOKEN).block(TIMEOUT)).isEqualTo(204);
    }

    @Test
    @DisplayName("콜백 원문에 중복 키가 있으면 400으로 거절한다")
    void rejectsDuplicateJsonKeysBeforeApplyingTheResult() {
        var job = createJob(1, 1);
        var valid = mapper.writeValueAsString(success(1, job.sessionId(), "보고서"));
        var duplicateAttempt = valid.replace("\"attemptNo\":1", "\"attemptNo\":2,\"attemptNo\":1");
        var duplicateGrade = valid.replace("\"grade\":\"BLUE\"", "\"grade\":\"RED\",\"grade\":\"BLUE\"");

        assertThat(duplicateAttempt).isNotEqualTo(valid);
        assertThat(duplicateGrade).isNotEqualTo(valid);
        assertThat(post(job.id(), duplicateAttempt, TOKEN).block(TIMEOUT)).isEqualTo(400);
        assertThat(post(job.id(), duplicateGrade, TOKEN).block(TIMEOUT)).isEqualTo(400);
        assertThat(state(job.id())).containsEntry("job_status", "PENDING");
        assertThat(reportCount(job.sessionId())).isZero();
        assertThat(post(job.id(), valid, TOKEN).block(TIMEOUT)).isEqualTo(204);
    }

    @Test
    @DisplayName("현재 시도의 실패 결과만 기록하고 동일 오류 재전송에는 204를 반환한다")
    void storesFailureAndProtectsAgainstStaleAttempts() {
        var job = createJob(2, 1);
        saveCheckpoint(job.sessionId());
        var stale = success(1, job.sessionId(), "이전 시도");
        var failure = Map.of("attemptNo", 2, "status", "FAILED", "errorCode", "TIMEOUT");

        assertThat(post(job.id(), stale, TOKEN).block(TIMEOUT)).isEqualTo(409);
        assertThat(post(job.id(), failure, TOKEN).block(TIMEOUT)).isEqualTo(204);
        assertThat(post(job.id(), failure, TOKEN).block(TIMEOUT)).isEqualTo(204);
        assertThat(post(job.id(), success(2, job.sessionId(), "늦은 성공"), TOKEN).block(TIMEOUT)).isEqualTo(409);
        assertThat(state(job.id())).containsEntry("job_status", "FAILED").containsEntry("error_code", "TIMEOUT")
                .containsEntry("session_status", "EVALUATION_FAILED").containsEntry("completed", true);
        assertThat(reportCount(job.sessionId())).isZero();
        assertThat(hasCheckpoint(job.sessionId())).isTrue();
    }

    @Test
    @DisplayName("잘못된 형식·다른 회차·미전송 작업·존재하지 않는 작업을 구분한다")
    void rejectsInvalidAndUnsolicitedResults() {
        var job = createJob(1, 1);
        var unsent = createJob(1, 0);

        assertThat(post(job.id(), Map.of("attemptNo", 1.9, "status", "FAILED", "errorCode", "TIMEOUT"), TOKEN)
                .block(TIMEOUT)).isEqualTo(400);
        assertThat(post(job.id(), Map.of("attemptNo", 1, "status", 0), TOKEN).block(TIMEOUT)).isEqualTo(400);
        assertThat(post(job.id(), success(1, unsent.sessionId(), "다른 회차"), TOKEN).block(TIMEOUT)).isEqualTo(409);
        assertThat(post(unsent.id(), success(1, unsent.sessionId(), "미전송"), TOKEN).block(TIMEOUT)).isEqualTo(409);
        assertThat(post(new UUID(0, 1), success(1, job.sessionId(), "없는 작업"), TOKEN).block(TIMEOUT)).isEqualTo(404);
        assertThat(state(job.id())).containsEntry("job_status", "PENDING").containsEntry("session_status", "EVALUATING");
        assertThat(reportCount(job.sessionId())).isZero();
    }

    private Mono<Integer> post(UUID jobId, Object body, String token) {
        return WebClient.create(TestHttp.baseUrl(port)).post().uri(PATH, jobId).contentType(MediaType.APPLICATION_JSON)
                .headers(headers -> {
                    if (token != null) {
                        headers.setBearerAuth(token);
                    }
                })
                .bodyValue(body).exchangeToMono(response -> Mono.just(response.statusCode().value()));
    }

    private static Map<String, Object> success(int attemptNo, long sessionId, String detail) {
        return Map.of("attemptNo", attemptNo, "status", "SUCCEEDED", "reportVersion", VERSION,
                "report", Map.of("sessionId", Long.toString(sessionId), "questions",
                        List.of(Map.of("questionRef", "q1", "grade", "BLUE", "resolution", "RESOLVED",
                                "updateStatus", "complete")), "detail", detail));
    }

    private static Map<String, Object> success(long sessionId, String version, List<?> questions, String detail) {
        return Map.of("attemptNo", 1, "status", "SUCCEEDED", "reportVersion", version,
                "report", Map.of("sessionId", Long.toString(sessionId), "questions", questions, "detail", detail));
    }

    private Job createJob(int attemptNo, int dispatchAttempts) {
        return database.sql("""
                WITH created AS (
                    INSERT INTO sessions(project_id, user_id, status, started_at, ended_at)
                    SELECT id, user_id, 'EVALUATING', now(), now() FROM projects WHERE id = 1 RETURNING id
                )
                INSERT INTO evaluation_jobs(session_id, attempt_no, dispatch_attempts, next_dispatch_at)
                SELECT id, :attemptNo, :dispatchAttempts, now() + interval '1 day' FROM created RETURNING job_id, session_id
                """).bind("attemptNo", attemptNo).bind("dispatchAttempts", dispatchAttempts)
                .map((row, metadata) -> new Job(row.get("job_id", UUID.class), row.get("session_id", Long.class)))
                .one().block(TIMEOUT);
    }

    private Map<String, Object> state(UUID jobId) {
        return database.sql("""
                SELECT j.status::text AS job_status, s.status::text AS session_status,
                       j.error_code, j.completed_at IS NOT NULL AS completed
                FROM evaluation_jobs j JOIN sessions s ON s.id = j.session_id WHERE j.job_id = :jobId
                """).bind("jobId", jobId).fetch().one().block(TIMEOUT);
    }

    private long reportCount(long sessionId) {
        return database.sql("SELECT count(*) FROM session_reports WHERE session_id = :id")
                .bind("id", sessionId).mapValue(Long.class).one().block(TIMEOUT);
    }

    private void saveCheckpoint(long sessionId) {
        database.sql("""
                INSERT INTO session_checkpoints (session_id, schema_version, revision, snapshot)
                VALUES (:id, 1, 1, '{}')
                """).bind("id", sessionId).fetch().rowsUpdated().block(TIMEOUT);
    }

    private boolean hasCheckpoint(long sessionId) {
        return Boolean.TRUE.equals(database.sql("SELECT EXISTS (SELECT 1 FROM session_checkpoints WHERE session_id = :id)")
                .bind("id", sessionId).mapValue(Boolean.class).one().block(TIMEOUT));
    }

    private record Job(UUID id, long sessionId) {}
}
