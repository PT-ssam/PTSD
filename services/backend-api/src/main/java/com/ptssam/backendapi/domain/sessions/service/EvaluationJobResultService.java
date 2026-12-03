package com.ptssam.backendapi.domain.sessions.service;

import com.ptssam.backendapi.domain.sessions.dto.EvaluationJobClaim;
import com.ptssam.backendapi.domain.sessions.dto.EvaluationJobResult;
import com.ptssam.backendapi.domain.sessions.dto.EvaluationJobState;
import com.ptssam.backendapi.domain.sessions.repository.EvaluationJobRepository;
import com.ptssam.backendapi.global.db.JobLockTimeout;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Mono;
import tools.jackson.core.JacksonException;
import tools.jackson.databind.DeserializationFeature;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.ObjectMapper;
import tools.jackson.databind.ObjectReader;

import java.util.HashSet;
import java.util.Objects;
import java.util.Set;
import java.util.UUID;
import java.util.regex.Pattern;

@Service
public class EvaluationJobResultService {
    private static final Pattern ERROR_CODE = Pattern.compile("[A-Z][A-Z0-9_]{0,63}");
    private static final String REPORT_VERSION = "ptssam.report/v1";
    private static final Set<String> GRADES = Set.of("BLUE", "YELLOW", "RED");
    private static final Set<String> RESOLUTIONS = Set.of("RESOLVED", "UNVERIFIABLE", "UNRESOLVED");
    private final EvaluationJobRepository jobs;
    private final JobLockTimeout lockTimeout;
    private final ObjectReader resultReader;

    public EvaluationJobResultService(EvaluationJobRepository jobs, JobLockTimeout lockTimeout, ObjectMapper mapper) {
        this.jobs = jobs;
        this.lockTimeout = lockTimeout;
        this.resultReader = mapper.readerFor(JsonNode.class)
                .with(DeserializationFeature.FAIL_ON_READING_DUP_TREE_KEY);
    }

    // 접수 응답 전에 콜백이 와도, 전송을 시작한 현재 시도의 결과라면 저장한다.
    @Transactional
    public Mono<Void> apply(UUID jobId, byte[] body) {
        return Mono.defer(() -> {
            EvaluationJobResult result = parse(readResult(body));
            return lockTimeout.apply(jobs.lockResult(jobId)
                    .switchIfEmpty(Mono.error(new ResponseStatusException(HttpStatus.NOT_FOUND, "평가 작업을 찾을 수 없습니다.")))
                    .flatMap(job -> applyLocked(jobId, job, result)), "평가 결과를 잠시 후 다시 전송해 주세요.");
        });
    }

    // 콜백이 먼저 반영되었거나 조회 선점이 바뀌었으면 늦은 GET은 무시한다.
    @Transactional
    public Mono<Void> applyRecovered(EvaluationJobClaim claim, JsonNode body) {
        return Mono.defer(() -> {
            EvaluationJobResult result = parse(body);
            return lockTimeout.apply(jobs.lockResult(claim.jobId())
                    .filter(job -> job.attemptNo() == claim.attemptNo()
                            && job.dispatchAttempts() == claim.dispatchAttempts()
                            && job.nextDispatchAt().isEqual(claim.leaseUntil())
                            && "EVALUATING".equals(job.sessionStatus()))
                    .flatMap(job -> applyLocked(claim.jobId(), job, result)), "평가 결과를 잠시 후 다시 조회해 주세요.");
        });
    }

    // 콜백과 GET에서 Jackson이 중복 키를 덮어쓰기 전에 원문을 검사한다.
    JsonNode readResult(byte[] body) {
        try {
            return resultReader.readTree(body);
        } catch (JacksonException error) {
            throw invalid();
        }
    }

    private Mono<Void> applyLocked(UUID jobId, EvaluationJobState job, EvaluationJobResult result) {
        if (job.attemptNo() != result.attemptNo() || job.dispatchAttempts() == 0
                || (result.succeeded() && !Long.toString(job.sessionId()).equals(result.report().path("sessionId").asString()))) {
            return Mono.error(conflict());
        }
        if ("FAILED".equals(job.jobStatus()) || "SUCCEEDED".equals(job.jobStatus())) {
            if (!job.jobStatus().equals(result.status()) || !Objects.equals(job.errorCode(), result.errorCode())) {
                return Mono.error(conflict());
            }
            return result.succeeded() ? jobs.matchesReport(job.sessionId(), result).filter(Boolean.TRUE::equals)
                    .switchIfEmpty(Mono.error(conflict())).then() : Mono.empty();
        }
        if (!"EVALUATING".equals(job.sessionStatus())) {
            return Mono.error(conflict());
        }
        Mono<Void> save = result.succeeded() ? jobs.saveReport(job.sessionId(), result) : Mono.empty();
        return save.then(jobs.finish(jobId, result)).filter(updated -> updated == 1)
                .switchIfEmpty(Mono.error(conflict()))
                .then(result.succeeded() ? jobs.deleteCheckpoint(job.sessionId()) : Mono.empty())
                .then(jobs.recordResult(job.userId(), job.projectId(), job.sessionId(), jobId, job.attemptNo(), result.succeeded()));
    }

    private static EvaluationJobResult parse(JsonNode body) {
        if (body == null || !body.isObject()) {
            throw invalid();
        }
        var attempt = body.path("attemptNo");
        if (!attempt.isIntegralNumber() || !attempt.canConvertToInt() || attempt.asInt() < 1) {
            throw invalid();
        }
        String status = text(body.get("status"));
        String code = text(body.get("errorCode"));
        String version = text(body.get("reportVersion"));
        JsonNode report = body.get("report");
        if ("FAILED".equals(status) && code != null && ERROR_CODE.matcher(code).matches()
                && version == null && (report == null || report.isNull())) {
            return new EvaluationJobResult(attempt.asInt(), status, code, null, null);
        }
        if ("SUCCEEDED".equals(status) && code == null && REPORT_VERSION.equals(version)
                && report != null && report.isObject() && report.path("sessionId").isString()
                && report.path("questions").isArray()) {
            // 하나의 회차에서는 질문 참조값이 한 질문만 가리켜야 한다.
            Set<String> questionRefs = new HashSet<>();
            for (JsonNode question : report.path("questions")) {
                if (!validQuestion(question) || !questionRefs.add(question.get("questionRef").asString())) {
                    throw invalid();
                }
            }
            return new EvaluationJobResult(attempt.asInt(), status, null, version, report);
        }
        throw invalid();
    }

    private static boolean validQuestion(JsonNode question) {
        if (!question.isObject()) {
            return false;
        }
        String ref = text(question.get("questionRef"));
        String grade = text(question.get("grade"));
        String resolution = text(question.get("resolution"));
        if (ref == null || ref.isBlank() || ref.indexOf(0) >= 0 || grade == null || !GRADES.contains(grade)
                || resolution == null || !RESOLUTIONS.contains(resolution)) {
            return false;
        }
        JsonNode feedback = question.path("feedback");
        JsonNode topic = question.path("topic");
        JsonNode answerFeedback = question.path("answerFeedback");
        if ((!feedback.isMissingNode() && !feedback.isString())
                || (!topic.isMissingNode() && !topic.isNull() && !topic.isString())
                || (!answerFeedback.isMissingNode() && !answerFeedback.isNull() && !validAnswerFeedback(answerFeedback))) {
            return false;
        }
        String update = text(question.get("updateStatus"));
        if (update == null) {
            return true;
        }
        return switch (update) {
            case "complete" -> "BLUE".equals(grade) && "RESOLVED".equals(resolution);
            case "hold" -> "YELLOW".equals(grade) && "UNVERIFIABLE".equals(resolution);
            case "incomplete" -> "RED".equals(grade) && "UNRESOLVED".equals(resolution);
            default -> false;
        };
    }

    private static boolean validAnswerFeedback(JsonNode value) {
        if (!value.isObject() || !value.path("summary").isString()
                || !stringArray(value.path("weakLogic")) || !stringArray(value.path("suggestions"))
                || !value.path("numericIssues").isArray()) {
            return false;
        }
        int expectedSize = 4;
        if (value.has("praiseShort")) {
            if (!value.path("praiseShort").isString()) {
                return false;
            }
            expectedSize++;
        }
        if (value.has("improveShort")) {
            if (!value.path("improveShort").isString()) {
                return false;
            }
            expectedSize++;
        }
        if (value.size() != expectedSize) {
            return false;
        }
        for (JsonNode issue : value.path("numericIssues")) {
            if (!issue.isObject() || !issue.path("claim").isString() || !issue.path("correct").isString()
                    || (issue.has("locator") && !issue.path("locator").isString())
                    || issue.size() != (issue.has("locator") ? 3 : 2)) {
                return false;
            }
        }
        return true;
    }

    private static boolean stringArray(JsonNode array) {
        if (!array.isArray()) {
            return false;
        }
        for (JsonNode item : array) {
            if (!item.isString()) {
                return false;
            }
        }
        return true;
    }

    private static String text(JsonNode node) {
        if (node == null || node.isNull()) {
            return null;
        }
        if (!node.isString()) {
            throw invalid();
        }
        return node.asString();
    }

    private static ResponseStatusException invalid() {
        return new ResponseStatusException(HttpStatus.BAD_REQUEST, "평가 결과 형식이 올바르지 않습니다.");
    }

    private static ResponseStatusException conflict() {
        return new ResponseStatusException(HttpStatus.CONFLICT, "현재 평가 작업과 결과가 일치하지 않습니다.");
    }
}
