package com.ptssam.backendapi.domain.sessions;

import com.ptssam.backendapi.domain.sessions.repository.EvaluationJobRepository;
import com.ptssam.backendapi.domain.sessions.service.EvaluationJobDispatcher;
import com.ptssam.backendapi.domain.sessions.service.EvaluationJobReconciler;
import com.ptssam.backendapi.domain.sessions.service.EvaluationJobResultService;
import com.ptssam.backendapi.support.TestHttp;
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
import org.springframework.transaction.ReactiveTransactionManager;
import org.springframework.transaction.reactive.TransactionalOperator;
import org.springframework.web.reactive.function.client.WebClient;
import org.reactivestreams.Publisher;
import reactor.core.publisher.Mono;
import reactor.core.publisher.Sinks;
import reactor.netty.DisposableServer;
import reactor.netty.http.server.HttpServer;
import reactor.netty.http.server.HttpServerRequest;
import reactor.netty.http.server.HttpServerResponse;
import tools.jackson.databind.ObjectMapper;

import java.net.URI;
import java.time.Duration;
import java.time.OffsetDateTime;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.Queue;
import java.util.concurrent.ConcurrentLinkedQueue;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;
import java.util.function.BiFunction;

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
    @Autowired EvaluationJobResultService results;
    @Autowired ReactiveTransactionManager transactionManager;
    @LocalServerPort int port;
    private DisposableServer lookupAi;

    private List<String> notificationTypes(long sessionId) {
        return database.sql("SELECT type FROM user_notifications WHERE payload->>'sessionId'=CAST(:id AS text)")
                .bind("id", sessionId).mapValue(String.class).all().collectList().block(TIMEOUT);
    }

    @AfterEach
    void closeLookupAi() {
        if (lookupAi != null) {
            lookupAi.disposeNow(TIMEOUT);
        }
    }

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
        assertThat(notificationTypes(job.sessionId())).containsExactly("SESSION_REPORT_READY");
        assertThat(reportCount(job.sessionId())).isEqualTo(1);
    }

    @Test
    @DisplayName("호출 트랜잭션이 롤백되면 보고서·작업 결과·알림을 함께 되돌린다")
    void rollsBackNotificationWithTerminalResult() {
        var job = createJob(1, 1);
        byte[] body = mapper.writeValueAsBytes(success(1, job.sessionId(), "보고서"));
        var visibleBeforeRollback = TransactionalOperator.create(transactionManager).execute(tx ->
                results.apply(job.id(), body)
                        .then(database.sql("SELECT type FROM user_notifications WHERE payload->>'sessionId'=CAST(:id AS text)")
                                .bind("id", job.sessionId()).mapValue(String.class).one())
                        .doOnNext(type -> tx.setRollbackOnly())).single().block(TIMEOUT);

        assertThat(visibleBeforeRollback).isEqualTo("SESSION_REPORT_READY");
        assertThat(notificationTypes(job.sessionId())).isEmpty();
        assertThat(reportCount(job.sessionId())).isZero();
        assertThat(state(job.id())).containsEntry("job_status", "PENDING").containsEntry("session_status", "EVALUATING");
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
        assertThat(notificationTypes(job.sessionId())).containsExactly(successWon ? "SESSION_REPORT_READY" : "SESSION_REPORT_FAILED");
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
    @DisplayName("한 회차의 질문 참조값이 중복되면 보고서를 저장하지 않는다")
    void rejectsDuplicateQuestionReferencesInOneReport() {
        var job = createJob(1, 1);
        saveCheckpoint(job.sessionId());
        var first = Map.of("questionRef", "q1", "grade", "BLUE", "resolution", "RESOLVED");
        var duplicate = Map.of("questionRef", "q1", "grade", "RED", "resolution", "UNRESOLVED");

        assertThat(post(job.id(), success(job.sessionId(), VERSION, List.of(first, duplicate), ""), TOKEN)
                .block(TIMEOUT)).isEqualTo(400);
        assertThat(state(job.id())).containsEntry("job_status", "PENDING").containsEntry("session_status", "EVALUATING");
        assertThat(reportCount(job.sessionId())).isZero();
        assertThat(hasCheckpoint(job.sessionId())).isTrue();

        var second = Map.of("questionRef", "q2", "grade", "RED", "resolution", "UNRESOLVED");
        assertThat(post(job.id(), success(job.sessionId(), VERSION, List.of(first, second), ""), TOKEN)
                .block(TIMEOUT)).isEqualTo(204);
        assertThat(reportCount(job.sessionId())).isEqualTo(1);
    }

    @Test
    @DisplayName("선택 피드백이 있으면 v1 구조를 검사하고 유효한 값은 그대로 저장한다")
    void validatesOptionalQuestionFeedback() {
        var job = createJob(1, 1);
        var question = new HashMap<String, Object>(Map.of("questionRef", "q1", "grade", "YELLOW",
                "resolution", "UNVERIFIABLE", "updateStatus", "hold", "feedback", 1));

        assertThat(post(job.id(), success(job.sessionId(), VERSION, List.of(question), ""), TOKEN)
                .block(TIMEOUT)).isEqualTo(400);
        question.put("feedback", "피드백");
        var answerFeedback = new HashMap<String, Object>(Map.of("summary", "요약", "weakLogic", List.of(),
                "suggestions", List.of(), "numericIssues", List.of(Map.of("claim", "1시간"))));
        question.put("answerFeedback", answerFeedback);
        assertThat(post(job.id(), success(job.sessionId(), VERSION, List.of(question), ""), TOKEN)
                .block(TIMEOUT)).isEqualTo(400);
        assertThat(reportCount(job.sessionId())).isZero();

        answerFeedback.put("numericIssues", List.of(Map.of("claim", "1시간", "correct", "30분", "locator", "p.1")));
        assertThat(post(job.id(), success(job.sessionId(), VERSION, List.of(question), ""), TOKEN)
                .block(TIMEOUT)).isEqualTo(204);
        assertThat(reportCount(job.sessionId())).isEqualTo(1);
    }

    @Test
    @DisplayName("구버전 4필드와 신버전 6필드(praiseShort·improveShort) answerFeedback을 모두 저장·조회하고 비정상 타입·미허용 키는 거절한다")
    void acceptsLegacyFourFieldAndNewSixFieldAnswerFeedback() {
        var job = createJob(1, 1);

        var badType = new HashMap<String, Object>(Map.of("questionRef", "q-bad-type", "grade", "YELLOW",
                "resolution", "UNVERIFIABLE", "updateStatus", "hold", "feedback", "피드백",
                "answerFeedback", Map.of("summary", "요약", "weakLogic", List.of(), "suggestions", List.of(),
                        "numericIssues", List.of(), "praiseShort", 123, "improveShort", "")));
        assertThat(post(job.id(), success(job.sessionId(), VERSION, List.of(badType), ""), TOKEN)
                .block(TIMEOUT)).isEqualTo(400);

        var unknownKey = new HashMap<String, Object>(Map.of("questionRef", "q-extra", "grade", "YELLOW",
                "resolution", "UNVERIFIABLE", "updateStatus", "hold", "feedback", "피드백",
                "answerFeedback", Map.of("summary", "요약", "weakLogic", List.of(), "suggestions", List.of(),
                        "numericIssues", List.of(), "praiseShort", "명확함", "extra", "nope")));
        assertThat(post(job.id(), success(job.sessionId(), VERSION, List.of(unknownKey), ""), TOKEN)
                .block(TIMEOUT)).isEqualTo(400);
        assertThat(reportCount(job.sessionId())).isZero();

        var legacy4 = Map.of("questionRef", "q-legacy-4", "grade", "BLUE", "resolution", "RESOLVED",
                "updateStatus", "complete", "feedback", "구버전 장문 피드백",
                "answerFeedback", Map.of("summary", "구버전 요약", "weakLogic", List.of(),
                        "suggestions", List.of(), "numericIssues", List.of()));
        var modern6 = Map.of("questionRef", "q-modern-6", "topic", "예산 산출 근거",
                "grade", "YELLOW", "resolution", "UNVERIFIABLE", "updateStatus", "hold",
                "feedback", "신버전 장문 피드백",
                "answerFeedback", Map.of("summary", "신버전 요약", "weakLogic", List.of("근거 부족"),
                        "suggestions", List.of("수치 보강"), "numericIssues", List.of(),
                        "praiseShort", "핵심 예산 구조를 제시함", "improveShort", "항목별 단가 근거 보강 필요"));
        var modernEmptyShort = new HashMap<String, Object>();
        modernEmptyShort.put("questionRef", "q-modern-empty");
        modernEmptyShort.put("topic", null);
        modernEmptyShort.put("grade", "RED");
        modernEmptyShort.put("resolution", "UNRESOLVED");
        modernEmptyShort.put("updateStatus", "incomplete");
        modernEmptyShort.put("feedback", "미흡 피드백");
        modernEmptyShort.put("answerFeedback", Map.of("summary", "요약", "weakLogic", List.of(),
                "suggestions", List.of(), "numericIssues", List.of(),
                "praiseShort", "", "improveShort", ""));

        var payload = success(job.sessionId(), VERSION, List.of(legacy4, modern6, modernEmptyShort), "");
        assertThat(post(job.id(), payload, TOKEN).block(TIMEOUT)).isEqualTo(204);

        var savedJson = database.sql("SELECT report::text AS report FROM session_reports WHERE session_id = :id")
                .bind("id", job.sessionId()).mapValue(String.class).one().block(TIMEOUT);
        var savedQuestions = mapper.readTree(savedJson).path("questions");
        assertThat(savedQuestions).hasSize(3);
        assertThat(savedQuestions.get(0).path("answerFeedback").size()).isEqualTo(4);
        assertThat(savedQuestions.get(1).path("topic").asString()).isEqualTo("예산 산출 근거");
        assertThat(savedQuestions.get(1).path("answerFeedback").path("praiseShort").asString())
                .isEqualTo("핵심 예산 구조를 제시함");
        assertThat(savedQuestions.get(1).path("answerFeedback").path("improveShort").asString())
                .isEqualTo("항목별 단가 근거 보강 필요");
        assertThat(savedQuestions.get(2).path("topic").isNull()).isTrue();
        assertThat(savedQuestions.get(2).path("answerFeedback").path("praiseShort").asString()).isEmpty();
        assertThat(savedQuestions.get(2).path("answerFeedback").path("improveShort").asString()).isEmpty();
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

    @Test
    @DisplayName("콜백이 유실된 평가의 256 KiB 초과 결과를 GET으로 조회해 저장한다")
    void recoversLargeReportWhenCallbackIsLost() {
        var job = createJob(1, 1);
        markLookupDue(job, "DISPATCHED");
        var uri = new AtomicReference<String>();
        var auth = new AtomicReference<String>();
        String detail = "보고서 근거 ".repeat(16_000);
        var body = lookupResult(job, success(1, job.sessionId(), detail));
        EvaluationJobReconciler reconciler = startLookupAi((request, response) -> {
            uri.set(request.uri());
            auth.set(request.requestHeaders().get("Authorization"));
            return respond(response, 200, body);
        });
        assertThat(mapper.writeValueAsBytes(body).length).isGreaterThan(256 * 1024);

        reconciler.recover().block(TIMEOUT);

        assertThat(uri.get()).isEqualTo("/internal/evaluation-jobs/" + job.id() + "?attemptNo=1");
        assertThat(auth.get()).isEqualTo("Bearer " + TOKEN);
        assertThat(state(job.id())).containsEntry("job_status", "SUCCEEDED").containsEntry("session_status", "EVALUATED");
        assertThat(reportDetail(job.sessionId())).isEqualTo(detail);
        assertThat(notificationTypes(job.sessionId())).containsExactly("SESSION_REPORT_READY");
        assertThat(reportCount(job.sessionId())).isEqualTo(1);
    }

    @Test
    @DisplayName("GET 응답을 기다리는 동안 콜백이 먼저 확정되면 같은 보고서를 중복 저장하지 않는다")
    void preservesCallbackThatWonTheRecoveryRace() {
        var job = createJob(1, 1);
        markLookupDue(job, "DISPATCHED");
        Sinks.Empty<Void> requested = Sinks.empty();
        Sinks.Empty<Void> reply = Sinks.empty();
        var body = lookupResult(job, success(1, job.sessionId(), "조회 응답"));
        var reconciler = startLookupAi((request, response) -> {
            requested.tryEmitEmpty();
            return reply.asMono().then(Mono.defer(() -> respond(response, 200, body)));
        });
        var waiting = reconciler.recover().toFuture();
        try {
            requested.asMono().block(TIMEOUT);
            assertThat(post(job.id(), success(1, job.sessionId(), "콜백 응답"), TOKEN).block(TIMEOUT)).isEqualTo(204);
        } finally {
            reply.tryEmitEmpty();
            Mono.fromFuture(waiting).block(TIMEOUT);
        }
        assertThat(reportCount(job.sessionId())).isEqualTo(1);
        assertThat(reportDetail(job.sessionId())).isEqualTo("콜백 응답");
    }

    @Test
    @DisplayName("GET을 보낸 뒤 평가 시도가 교체되면 이전 평가 결과를 저장하지 않는다")
    void ignoresRecoveryResponseFromPreviousAttempt() {
        var job = createJob(1, 1);
        markLookupDue(job, "DISPATCHED");
        Sinks.Empty<Void> requested = Sinks.empty();
        Sinks.Empty<Void> reply = Sinks.empty();
        var body = lookupResult(job, success(1, job.sessionId(), "이전 시도"));
        body.put("progress", Map.of("done", 4, "total", 4));
        var reconciler = startLookupAi((request, response) -> {
            requested.tryEmitEmpty();
            return reply.asMono().then(Mono.defer(() -> respond(response, 200, body)));
        });
        var waiting = reconciler.recover().toFuture();
        try {
            requested.asMono().block(TIMEOUT);
            database.sql("UPDATE evaluation_jobs SET attempt_no = 2 WHERE job_id = :jobId")
                    .bind("jobId", job.id()).fetch().rowsUpdated().block(TIMEOUT);
        } finally {
            reply.tryEmitEmpty();
            Mono.fromFuture(waiting).block(TIMEOUT);
        }
        assertThat(state(job.id())).containsEntry("job_status", "DISPATCHED").containsEntry("session_status", "EVALUATING");
        assertThat(reportCount(job.sessionId())).isZero();
        assertThat(savedProgress(job)).isNull();
    }

    @Test
    @DisplayName("현재 시도의 유효한 진행률만 저장하고 같은 시도에서는 후퇴시키지 않는다")
    void keepsProgressWithinTheCurrentAttempt() {
        var job = createJob(1, 1);
        var sample = new AtomicReference<>(Map.of("done", 0, "total", 0));
        var attempt = new AtomicInteger(1);
        var reconciler = startLookupAi((request, response) -> respond(response, 200, Map.of(
                "jobId", job.id().toString(), "attemptNo", attempt.get(), "status", "RUNNING", "progress", sample.get())));

        markLookupDue(job, "DISPATCHED");
        reconciler.recover().block(TIMEOUT);
        assertThat(savedProgress(job)).isNull();

        for (int completed : new int[]{0, 2, 1, 4}) {
            sample.set(Map.of("done", completed, "total", 4));
            markLookupDue(job, "DISPATCHED");
            reconciler.recover().block(TIMEOUT);
            assertThat(savedProgress(job)).isEqualTo(switch (completed) {
                case 0 -> 0;
                case 4 -> 99;
                default -> 50;
            });
        }
        assertThat(state(job.id())).containsEntry("session_status", "EVALUATING");
        assertThat(reportCount(job.sessionId())).isZero();

        database.sql("UPDATE evaluation_jobs SET attempt_no = 2 WHERE job_id = :jobId")
                .bind("jobId", job.id()).fetch().rowsUpdated().block(TIMEOUT);
        assertThat(savedProgress(job)).isNull();
        attempt.set(2);
        sample.set(Map.of("done", 1, "total", 4));
        markLookupDue(job, "DISPATCHED");
        reconciler.recover().block(TIMEOUT);
        assertThat(savedProgress(job)).isEqualTo(25);

        sample.set(Map.of("done", 0, "total", 1, "percent", 62));
        markLookupDue(job, "DISPATCHED");
        reconciler.recover().block(TIMEOUT);
        assertThat(savedProgress(job)).isEqualTo(62);

        sample.set(Map.of("done", 0, "total", 1, "percent", 40));
        markLookupDue(job, "DISPATCHED");
        reconciler.recover().block(TIMEOUT);
        assertThat(savedProgress(job)).isEqualTo(62);
    }

    @Test
    @DisplayName("AI 채점 완료 후 보고서가 저장될 때까지는 99%를 유지한다")
    void keepsCompletedAiProgressWhileReportCannotBeSaved() {
        var job = createJob(1, 1);
        var invalid = lookupResult(job, success(1, job.sessionId(), "report"));
        invalid.put("reportVersion", "invalid");
        invalid.put("progress", Map.of("done", 4, "total", 4));
        var reconciler = startLookupAi((request, response) -> respond(response, 200, invalid));

        markLookupDue(job, "DISPATCHED");
        reconciler.recover().block(TIMEOUT);

        assertThat(savedProgress(job)).isEqualTo(99);
        assertThat(state(job.id())).containsEntry("session_status", "EVALUATING");
        assertThat(reportCount(job.sessionId())).isZero();
    }

    @Test
    @DisplayName("429나 일반 404와 달리 JOB_NOT_FOUND일 때만 동일 작업을 재전송한다")
    void resendsOnlyAfterExplicitJobNotFound() {
        var job = createJob(1, 4);
        var replyCode = new AtomicReference<>("NOT_FOUND");
        var outgoing = new AtomicReference<String>();
        var reconciler = startLookupAi((request, response) -> {
            if ("POST".equals(request.method().name())) {
                return request.receive().aggregate().asString().flatMap(body -> {
                    outgoing.set(body);
                    return response.status(202).send().then();
                });
            }
            return "TOO_MANY_REQUESTS".equals(replyCode.get())
                    ? response.status(429).send().then()
                    : respond(response, 404, Map.of("error", Map.of("code", replyCode.get())));
        });
        for (String ignored : List.of("TOO_MANY_REQUESTS", "NOT_FOUND")) {
            replyCode.set(ignored);
            markLookupDue(job, "PENDING");
            reconciler.recover().block(TIMEOUT);
            assertThat(outgoing.get()).isNull();
        }
        replyCode.set("JOB_NOT_FOUND");
        markLookupDue(job, "PENDING");
        reconciler.recover().block(TIMEOUT);

        assertThat(outgoing.get()).isNotNull();
        assertThat(mapper.readTree(outgoing.get())).isEqualTo(mapper.valueToTree(Map.of(
                "jobId", job.id().toString(), "attemptNo", 1, "sessionId", Long.toString(job.sessionId()),
                "projectId", "1", "mode", "PRACTICE")));
        assertThat(state(job.id())).containsEntry("job_status", "DISPATCHED").containsEntry("dispatch_attempts", 5);
    }

    @Test
    @DisplayName("AI가 더 높은 시도를 가지고 있으면 구버전 요청을 다시 보내지 않는다")
    void stopsResendingWhenAiHasANewerAttempt() {
        var job = createJob(1, 4);
        markLookupDue(job, "PENDING");
        var postCount = new AtomicInteger();
        Queue<String> lookups = new ConcurrentLinkedQueue<>();
        var reconciler = startLookupAi((request, response) -> {
            if ("POST".equals(request.method().name())) {
                postCount.incrementAndGet();
                return response.status(409).send().then();
            }
            lookups.add(request.uri());
            return request.uri().contains("?")
                    ? respond(response, 404, Map.of("error", Map.of("code", "JOB_NOT_FOUND")))
                    : respond(response, 200, Map.of("jobId", job.id().toString(), "attemptNo", 2, "status", "RUNNING"));
        });

        reconciler.recover().block(TIMEOUT);
        database.sql("UPDATE evaluation_jobs SET next_dispatch_at = now() WHERE job_id = :id")
                .bind("id", job.id()).fetch().rowsUpdated().block(TIMEOUT);
        reconciler.recover().block(TIMEOUT);

        String path = "/internal/evaluation-jobs/" + job.id();
        assertThat(lookups).containsExactly(path + "?attemptNo=1", path);
        assertThat(postCount.get()).isZero();
        assertThat(state(job.id())).containsEntry("job_status", "FAILED")
                .containsEntry("session_status", "EVALUATION_FAILED")
                .containsEntry("error_code", "AI_ATTEMPT_MISMATCH").containsEntry("dispatch_attempts", 4);
        assertThat(reportCount(job.sessionId())).isZero();
    }

    @Test
    @DisplayName("AI 최신 시도가 높아도 상태가 유효하지 않으면 평가 실패를 확정하지 않는다")
    void ignoresMalformedStatusFromANewerAttempt() {
        var job = createJob(1, 4);
        var latest = new HashMap<String, Object>(Map.of("jobId", job.id().toString(), "attemptNo", 2));
        var postCount = new AtomicInteger();
        var latestLookups = new AtomicInteger();
        var reconciler = startLookupAi((request, response) -> {
            if ("POST".equals(request.method().name())) {
                postCount.incrementAndGet();
                return response.status(409).send().then();
            }
            if (request.uri().contains("?")) {
                return respond(response, 404, Map.of("error", Map.of("code", "JOB_NOT_FOUND")));
            }
            latestLookups.incrementAndGet();
            return respond(response, 200, latest);
        });
        for (Object status : new Object[]{null, "UNKNOWN", 1}) {
            if (status == null) {
                latest.remove("status");
            } else {
                latest.put("status", status);
            }
            markLookupDue(job, "PENDING");
            reconciler.recover().block(TIMEOUT);
            assertThat(state(job.id())).containsEntry("job_status", "PENDING")
                    .containsEntry("session_status", "EVALUATING")
                    .containsEntry("dispatch_attempts", 4).containsEntry("error_code", null);
        }

        assertThat(latestLookups.get()).isEqualTo(3);
        assertThat(postCount.get()).isZero();
        assertThat(reportCount(job.sessionId())).isZero();
    }

    @Test
    @DisplayName("AI가 이전 시도만 가지고 있으면 BE의 현재 시도 번호로 다시 보낸다")
    void resendsCurrentAttemptWhenAiOnlyHasAnOlderAttempt() {
        var job = createJob(2, 4);
        markLookupDue(job, "PENDING");
        var outgoing = new AtomicReference<String>();
        var reconciler = startLookupAi((request, response) -> {
            if ("POST".equals(request.method().name())) {
                return request.receive().aggregate().asString().flatMap(body -> {
                    outgoing.set(body);
                    return response.status(202).send().then();
                });
            }
            return request.uri().endsWith("?attemptNo=2")
                    ? respond(response, 404, Map.of("error", Map.of("code", "JOB_NOT_FOUND")))
                    : respond(response, 200, Map.of("jobId", job.id().toString(), "attemptNo", 1, "status", "RUNNING"));
        });

        reconciler.recover().block(TIMEOUT);

        assertThat(outgoing.get()).isNotNull();
        assertThat(mapper.readTree(outgoing.get())).isEqualTo(mapper.valueToTree(Map.of(
                "jobId", job.id().toString(), "attemptNo", 2, "sessionId", Long.toString(job.sessionId()),
                "projectId", "1", "mode", "PRACTICE")));
        assertThat(state(job.id())).containsEntry("job_status", "DISPATCHED").containsEntry("dispatch_attempts", 5);
    }

    @Test
    @DisplayName("두 조회 사이에 같은 시도가 접수되면 재전송 없이 조회 결과를 반영한다")
    void usesCurrentAttemptFoundBySecondLookup() {
        var job = createJob(1, 4);
        markLookupDue(job, "PENDING");
        var posts = new AtomicInteger();
        var reconciler = startLookupAi((request, response) -> {
            if ("POST".equals(request.method().name())) {
                posts.incrementAndGet();
                return response.status(202).send().then();
            }
            return request.uri().contains("?")
                    ? respond(response, 404, Map.of("error", Map.of("code", "JOB_NOT_FOUND")))
                    : respond(response, 200, Map.of("jobId", job.id().toString(), "attemptNo", 1, "status", "RUNNING"));
        });

        reconciler.recover().block(TIMEOUT);

        assertThat(posts.get()).isZero();
        assertThat(state(job.id())).containsEntry("job_status", "DISPATCHED").containsEntry("dispatch_attempts", 4);
    }

    @Test
    @DisplayName("대기 중인 평가를 AI가 실행 중이면 다시 접수하지 않고 새 heartbeat만 반영한다")
    void recordsRemoteHeartbeatForUncertainJob() {
        var job = createJob(1, 4);
        markLookupDue(job, "PENDING");
        String heartbeat = "2026-11-24T08:00:00Z";
        var reconciler = startLookupAi((request, response) -> respond(response, 200, Map.of("jobId", job.id().toString(),
                "attemptNo", 1, "status", "RUNNING", "heartbeatAt", heartbeat)));

        reconciler.recover().block(TIMEOUT);

        var current = state(job.id());
        assertThat(current).containsEntry("job_status", "DISPATCHED").containsEntry("dispatch_attempts", 4);
        assertThat(((OffsetDateTime) current.get("last_heartbeat_at")).toInstant())
                .isEqualTo(OffsetDateTime.parse(heartbeat).toInstant());
        assertThat(reportCount(job.sessionId())).isZero();
    }

    @Test
    @DisplayName("2 MiB를 넘는 GET 결과가 오면 현재 평가와 보고서 상태를 유지한다")
    void leavesOversizedLookupUnapplied() {
        var job = createJob(1, 1);
        markLookupDue(job, "DISPATCHED");
        var body = lookupResult(job, success(1, job.sessionId(), "x".repeat(2 * 1024 * 1024)));
        var served = new AtomicReference<String>();
        var reconciler = startLookupAi((request, response) -> {
            served.set(request.uri());
            return respond(response, 200, body);
        });

        reconciler.recover().block(TIMEOUT);

        assertThat(served.get()).endsWith("?attemptNo=1");
        assertThat(state(job.id())).containsEntry("job_status", "DISPATCHED").containsEntry("session_status", "EVALUATING");
        assertThat(reportCount(job.sessionId())).isZero();
    }

    private EvaluationJobReconciler startLookupAi(BiFunction<HttpServerRequest, HttpServerResponse, Publisher<Void>> exchange) {
        lookupAi = HttpServer.create().host("127.0.0.1").port(0).route(routes -> routes
                .get("/internal/evaluation-jobs/{jobId}", exchange).post("/internal/evaluation-jobs", exchange)).bindNow(TIMEOUT);
        URI url = URI.create("ws://127.0.0.1:" + lookupAi.port() + "/ws");
        return new EvaluationJobReconciler(repository, results, new EvaluationJobDispatcher(repository, url, TOKEN), url, TOKEN);
    }

    private Mono<Void> respond(HttpServerResponse response, int status, Object body) {
        return response.status(status).header("Content-Type", "application/json")
                .sendString(Mono.just(mapper.writeValueAsString(body))).then();
    }

    private static Map<String, Object> lookupResult(Job job, Map<String, Object> outcome) {
        var body = new HashMap<>(outcome);
        body.put("jobId", job.id().toString());
        return body;
    }

    private void markLookupDue(Job job, String status) {
        database.sql("""
                UPDATE evaluation_jobs SET status = CAST(:status AS evaluation_job_status), next_dispatch_at = now()
                WHERE job_id = :jobId
                """).bind("status", status).bind("jobId", job.id()).fetch().rowsUpdated().block(TIMEOUT);
    }

    private String reportDetail(long sessionId) {
        return database.sql("SELECT report->>'detail' FROM session_reports WHERE session_id = :id")
                .bind("id", sessionId).mapValue(String.class).one().block(TIMEOUT);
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
                       j.error_code, j.completed_at IS NOT NULL AS completed, j.dispatch_attempts, j.last_heartbeat_at
                FROM evaluation_jobs j JOIN sessions s ON s.id = j.session_id WHERE j.job_id = :jobId
                """).bind("jobId", jobId).fetch().one().block(TIMEOUT);
    }

    private Integer savedProgress(Job job) {
        return database.sql("""
                SELECT progress_percent FROM evaluation_jobs
                WHERE job_id = :jobId AND progress_attempt_no = attempt_no
                """).bind("jobId", job.id()).mapValue(Integer.class).one().block(TIMEOUT);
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
