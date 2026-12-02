package com.ptssam.backendapi.domain.projects.service;

import com.ptssam.backendapi.domain.notifications.NotificationService;
import com.ptssam.backendapi.domain.projects.dto.DocumentJobClaim;
import com.ptssam.backendapi.domain.projects.dto.DocumentJobDispatch;
import com.ptssam.backendapi.domain.projects.dto.DocumentJobResult;
import com.ptssam.backendapi.domain.projects.dto.InitialDraftDispatch;
import com.ptssam.backendapi.domain.projects.dto.InitialDraftOption;
import com.ptssam.backendapi.domain.projects.dto.InitialDraftOptionRow;
import com.ptssam.backendapi.domain.projects.dto.InitialDraftRequest;
import com.ptssam.backendapi.domain.projects.entity.DocumentJobStatus;
import com.ptssam.backendapi.domain.projects.entity.ProjectStatus;
import com.ptssam.backendapi.domain.projects.repository.DocumentJobRepository;
import com.ptssam.backendapi.domain.projects.repository.FileEmbeddingJobRepository;
import com.ptssam.backendapi.domain.projects.repository.FileEmbeddingJobRepository.EmbeddingDispatch;
import com.ptssam.backendapi.domain.projects.repository.FileParsingJobRepository;
import com.ptssam.backendapi.global.config.FileEmbeddingIndexConfiguration;
import com.ptssam.backendapi.global.db.JobLockTimeout;
import tools.jackson.databind.ObjectMapper;
import lombok.RequiredArgsConstructor;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

import com.ptssam.backendapi.domain.personas.dto.PersonaDraft;
import com.ptssam.backendapi.domain.personas.dto.TechnologySpecialtyDraft;
import com.ptssam.backendapi.domain.personas.service.PersonaService;
import com.ptssam.backendapi.domain.projects.dto.InitialDraftLookup;
import com.ptssam.backendapi.domain.projects.dto.InitialDraftResult;
import java.time.Duration;
import java.time.format.DateTimeFormatter;
import java.time.format.DateTimeFormatterBuilder;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;

@Service
@RequiredArgsConstructor
public class DocumentJobService {
    private static final DateTimeFormatter DRAFT_SUBMITTED_AT = new DateTimeFormatterBuilder().appendInstant(6).toFormatter();

    private final FileParsingJobRepository fileJobs;
    private final FileEmbeddingJobRepository embeddingJobs;
    private final FileEmbeddingCompletionHook embeddingCompletion;

    private final NotificationService notifications;
    private final PersonaService personas;
    private final DocumentJobRepository repository;
    private final JobLockTimeout lockTimeout;
    private final ObjectMapper mapper;

    private final FileEmbeddingIndexConfiguration embeddingIndex;

    @Value("${app.document-jobs.initial-draft.require-job-id:false}")
    private boolean requireDraftJobId;

    // 선점 정보를 커밋한 뒤에 스케줄러가 AI에 요청할 수 있도록 작업 목록을 모아서 반환한다.
    @Transactional
    public Mono<List<DocumentJobDispatch>> claimDispatches(int limit, int maxAttempts, Duration lease, Duration grace) {
        return withLockTimeout(repository.claimDispatches(limit, maxAttempts, lease, grace).collectList());
    }

    @Transactional
    public Mono<List<InitialDraftDispatch>> claimInitialDrafts(int limit, int maxAttempts, Duration lease, Duration grace) {
        boolean requireEmbeddingIndex = embeddingIndex.enabled();
        // 초안을 선점하기 전에 제출 파일의 최종 실패를 프로젝트에 반영한다.
        return withLockTimeout(repository.failPendingDraftsWithFailedFiles(limit, requireEmbeddingIndex)
                .collectList().flatMapMany(Flux::fromIterable)
                .concatMap(project -> project.record(notifications, ProjectStatus.FAILED))
                .thenMany(repository.claimInitialDrafts(limit, maxAttempts, lease, grace, requireEmbeddingIndex))
                .concatMap(job -> draftRequestBody(job)
                        .map(body -> new InitialDraftDispatch(job.claim(), body)))
                .collectList());
    }

    // 재시도에서는 파일이나 선택지를 다시 읽지 않고 저장된 요청을 그대로 전달한다.
    private Mono<String> draftRequestBody(DocumentJobDispatch job) {
        UUID jobId = job.claim().jobId();
        return repository.findDraftRequest(jobId).switchIfEmpty(Mono.defer(() ->
                repository.findDraftFiles(jobId).collectList().flatMap(files ->
                        repository.findDraftOptions(job.projectId()).collectList().flatMap(rows -> {
                            // 수동 재시도는 기존 경로를 사용해도 이전 요청보다 나중에 만든 작업임을 전달한다.
                            String submittedAt = job.analysisAttempt() > 1
                                    || files.stream().anyMatch(file -> file.docJsonKey() != null)
                                    ? DRAFT_SUBMITTED_AT.format(job.createdAt()) : null;
                            var request = new InitialDraftRequest(jobId, Long.toString(job.projectId()), files,
                                    options(rows), submittedAt);
                            return repository.saveDraftRequest(jobId, mapper.writeValueAsString(request));
                        }))));
    }

    private static Map<String, List<InitialDraftOption>> options(List<InitialDraftOptionRow> rows) {
        Map<String, List<InitialDraftOption>> groups = new LinkedHashMap<>();
        for (String group : List.of("requiredFields", "positions", "genders", "affinities", "specialties")) {
            groups.put(group, new ArrayList<>());
        }
        for (InitialDraftOptionRow row : rows) {
            groups.get(row.group()).add(new InitialDraftOption(row.id(), row.name(), row.fieldId()));
        }
        return groups;
    }

    @Transactional
    public Mono<List<InitialDraftLookup>> claimDraftLookups(int limit, int attempts, Duration interval) {
        return withLockTimeout(repository.claimDraftLookups(limit, attempts, interval).collectList());
    }

    // 콜백과 GET 모두 기존 최초 구성 등록의 프로젝트 잠금을 사용한다.
    // 초안 완료 저장이 실패하면 위원·구성·후속 작업도 같은 트랜잭션에서 롤백한다.
    @Transactional
    public Mono<Long> registerDrafts(long projectId, List<PersonaDraft> drafts, UUID expectedJob) {
        return registerDrafts(projectId, drafts, null, expectedJob);
    }

    @Transactional
    public Mono<Long> registerDrafts(long projectId, List<PersonaDraft> drafts,
                                     List<TechnologySpecialtyDraft> technologySpecialties, UUID expectedJob) {
        if (expectedJob == null && requireDraftJobId) return Mono.error(draftJobConflict());
        Mono<Long> target = expectedJob == null ? Mono.just(projectId)
                : repository.lockProjectForJob(expectedJob).filter(id -> id == projectId)
                        .switchIfEmpty(Mono.error(draftJobConflict()));
        return withLockTimeout(target.flatMap(id -> personas.registerInitialSet(id, drafts, technologySpecialties))
                .flatMap(set -> repository.findDraftJob(projectId)
                        .flatMap(job -> job.equals(expectedJob)
                                ? finishDraftOrReplay(projectId, job, new DocumentJobResult(DocumentJobStatus.SUCCEEDED, null))
                                        .thenReturn(set)
                                : Mono.error(draftJobConflict()))
                        .switchIfEmpty(Mono.defer(() -> expectedJob == null
                                ? Mono.just(set) : Mono.error(draftJobConflict())))));
    }

    private static ResponseStatusException draftJobConflict() {
        return new ResponseStatusException(HttpStatus.CONFLICT, "현재 프로젝트의 최초 심사위원 생성 작업과 일치하지 않습니다.");
    }

    @Transactional
    public Mono<Void> applyDraftLookup(InitialDraftLookup lookup, InitialDraftResult result) {
        if (!lookup.jobId().equals(result.jobId()) || !Long.toString(lookup.projectId()).equals(result.projectId())) {
            return Mono.error(invalidResult());
        }
        return switch (result.status()) {
            case "QUEUED", "RUNNING" -> result.errorCode() == null && result.personas() == null
                    ? repository.confirmDraftAccepted(lookup.jobId()) : Mono.error(invalidResult());
            case "SUCCEEDED" -> result.errorCode() == null && result.personas() != null
                    ? registerDrafts(lookup.projectId(), result.personas(), result.technologySpecialties(), lookup.jobId()).then() : Mono.error(invalidResult());
            case "FAILED" -> {
                var failure = new DocumentJobResult(DocumentJobStatus.FAILED, result.errorCode());
                if (!failure.validTerminalResult() || result.personas() != null) yield Mono.error(invalidResult());
                yield withLockTimeout(repository.lockProjectForJob(lookup.jobId())
                        .filter(project -> project == lookup.projectId())
                        .flatMap(project -> finishDraftOrReplay(project, lookup.jobId(), failure)));
            }
            case null, default -> Mono.error(invalidResult());
        };
    }

    // 늦은 초안으로 복구한 프로젝트는 질문 생성을 기다리는 PROCESSING으로 돌린다.
    private Mono<Void> finishDraftOrReplay(long projectId, UUID jobId, DocumentJobResult result) {
        return repository.finishDraftJob(jobId, result)
                .flatMap(recovered -> {
                    if (recovered && result.status() == DocumentJobStatus.SUCCEEDED) {
                        return transitionProject(projectId, ProjectStatus.FAILED, ProjectStatus.PROCESSING).thenReturn(true);
                    }
                    if (!recovered && result.status() == DocumentJobStatus.FAILED) {
                        return transitionProject(projectId, ProjectStatus.FAILED).thenReturn(true);
                    }
                    return Mono.just(true);
                })
                .switchIfEmpty(Mono.defer(() -> requireSameResult(jobId, result).thenReturn(false))).then();
    }

    private Mono<Void> requireSameResult(UUID jobId, DocumentJobResult result) {
        return repository.findResult(jobId).filter(result::equals)
                .switchIfEmpty(Mono.error(new ResponseStatusException(HttpStatus.CONFLICT,
                        "현재 작업에 반영할 수 없는 결과입니다."))).then();
    }

    // 조회 시각을 저장하는 트랜잭션이 끝난 후 AI에 GET을 보낸다.
    @Transactional
    public Mono<List<UUID>> claimReconciliations(int limit, Duration interval) {
        return withLockTimeout(repository.claimReconciliations(limit, interval).collectList());
    }

    @Transactional
    public Mono<List<DocumentJobClaim>> claimUnconfirmedDispatches(int maxAttempts, int limit, Duration interval) {
        return withLockTimeout(repository.claimUnconfirmedDispatches(maxAttempts, limit, interval).collectList());
    }

    @Transactional
    public Mono<Void> markDispatched(DocumentJobClaim claim, Duration reconcileInterval) {
        return withLockTimeout(repository.markDispatched(claim, reconcileInterval));
    }

    @Transactional
    public Mono<Void> scheduleDispatchRetry(DocumentJobClaim claim, Duration delay) {
        return withLockTimeout(repository.scheduleDispatchRetry(claim, delay));
    }

    // 워커 콜백과 같은 순서로 프로젝트를 잠그고, 현재 시도에 한해 두 상태를 함께 실패로 바꾼다.
    @Transactional
    public Mono<Void> failDispatch(DocumentJobClaim claim, String errorCode) {
        return withLockTimeout(repository.lockProjectForJob(claim.jobId())
                .flatMap(projectId -> repository.failDispatch(claim, errorCode)
                        .filter(Boolean.TRUE::equals)
                        .flatMap(updated -> transitionProject(projectId, ProjectStatus.FAILED))));
    }

    // 작업과 프로젝트의 상태를 함께 바꾼다. 이미 반영한 동일한 결과는 성공으로 응답한다.
    @Transactional
    public Mono<Void> applyResult(UUID jobId, DocumentJobResult result) {
        if (!result.validTerminalResult()) {
            return Mono.error(invalidResult());
        }
        ProjectStatus projectStatus = result.status() == DocumentJobStatus.SUCCEEDED
                ? ProjectStatus.READY : ProjectStatus.FAILED;

        return withLockTimeout(repository.lockProjectForLegacyResult(jobId)
                .switchIfEmpty(Mono.error(new ResponseStatusException(HttpStatus.NOT_FOUND, "문서 처리 작업을 찾을 수 없습니다.")))
                .flatMap(projectId -> repository.finishJob(jobId, result)
                        .flatMap(updated -> {
                            if (updated) {
                                return transitionProject(projectId, projectStatus);
                            }
                            return repository.findResult(jobId)
                                    .filter(result::equals)
                                    .switchIfEmpty(Mono.error(new ResponseStatusException(
                                            HttpStatus.CONFLICT, "문서 처리 결과를 반영할 수 없는 상태입니다.")))
                                    .then();
                        })));
    }

    // 콜백과 유실 복구 모두 파싱 성공과 임베딩 작업 등록을 같은 트랜잭션에서 처리한다.
    @Transactional
    public Mono<Void> applyFileResult(UUID jobId, DocumentJobResult result) {
        if (!result.validTerminalResult()) {
            return Mono.error(invalidResult());
        }
        return withLockTimeout(fileJobs.lockAndMatchResult(jobId, result)
                .switchIfEmpty(Mono.error(new ResponseStatusException(HttpStatus.NOT_FOUND, "파일 파싱 작업을 찾을 수 없습니다.")))
                .flatMap(matches -> matches ? Mono.empty() : fileJobs.finishParsing(jobId, result)
                        .filter(updated -> updated == 1)
                        .switchIfEmpty(Mono.error(new ResponseStatusException(
                                HttpStatus.CONFLICT, "파일 파싱 결과를 반영할 수 없는 상태입니다."))).then())
                .then(result.status() == DocumentJobStatus.SUCCEEDED
                        ? embeddingJobs.enqueueForParsingJob(jobId) : Mono.empty()));
    }

    // 조회 결과는 현재 선점을 확인한 뒤 콜백과 동일한 트랜잭션에서 임베딩 작업까지 등록한다.
    @Transactional
    public Mono<Void> applyFileResult(DocumentJobClaim claim, DocumentJobResult result) {
        if (!result.validTerminalResult()) return Mono.error(invalidResult());
        return withLockTimeout(fileJobs.finishLookup(claim, result)
                .filter(updated -> updated == 1 && result.status() == DocumentJobStatus.SUCCEEDED)
                .flatMap(updated -> embeddingJobs.enqueueForParsingJob(claim.jobId())).then());
    }

    // AI 콜백과 상태 조회가 겹쳐도 같은 결과는 한 번만 확정한다.
    @Transactional
    public Mono<Void> applyFileEmbeddingResult(UUID jobId, DocumentJobResult result) {
        return finishEmbedding(jobId, result, null);
    }

    @Transactional
    public Mono<Void> applyFileEmbeddingResult(EmbeddingDispatch lookup, DocumentJobResult result) {
        return finishEmbedding(lookup.claim().jobId(), result, lookup);
    }

    private Mono<Void> finishEmbedding(UUID jobId, DocumentJobResult result, EmbeddingDispatch lookup) {
        if (!result.validTerminalResult()) return Mono.error(invalidResult());
        return withLockTimeout(embeddingJobs.finishResult(jobId, result, lookup)
                .filter(finished -> result.status() == DocumentJobStatus.SUCCEEDED)
                .flatMap(finished -> embeddingCompletion.onFirstSuccess(
                        finished.jobId(), finished.fileId(), finished.projectId())));
    }

    private static ResponseStatusException invalidResult() {
        return new ResponseStatusException(HttpStatus.BAD_REQUEST, "문서 처리 결과와 오류 코드를 확인해 주세요.");
    }

    private <T> Mono<T> withLockTimeout(Mono<T> operation) {
        return lockTimeout.apply(operation, "문서 작업을 잠시 후 다시 시도해 주세요.");
    }

    private Mono<Void> transitionProject(long projectId, ProjectStatus status) {
        return transitionProject(projectId, ProjectStatus.PROCESSING, status);
    }

    private Mono<Void> transitionProject(long projectId, ProjectStatus from, ProjectStatus to) {
        return repository.changeProjectStatus(projectId, from, to)
                .switchIfEmpty(Mono.error(new ResponseStatusException(
                        HttpStatus.CONFLICT, "문서 처리 중인 프로젝트가 아닙니다.")))
                .flatMap(project -> to == ProjectStatus.PROCESSING ? Mono.empty() : project.record(notifications, to));
    }
}
