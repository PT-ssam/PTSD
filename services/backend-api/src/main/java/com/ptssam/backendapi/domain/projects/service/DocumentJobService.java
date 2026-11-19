package com.ptssam.backendapi.domain.projects.service;

import com.ptssam.backendapi.domain.projects.dto.DocumentJobClaim;
import com.ptssam.backendapi.domain.projects.dto.DocumentJobDispatch;
import com.ptssam.backendapi.domain.projects.dto.DocumentJobResult;
import com.ptssam.backendapi.domain.projects.entity.DocumentJobStatus;
import com.ptssam.backendapi.domain.projects.entity.ProjectStatus;
import com.ptssam.backendapi.domain.projects.repository.DocumentJobRepository;
import com.ptssam.backendapi.domain.projects.repository.FileParsingJobRepository;
import io.r2dbc.spi.R2dbcException;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Mono;

import java.time.Duration;
import java.util.List;
import java.util.UUID;

@Service
public class DocumentJobService {

    private final FileParsingJobRepository fileJobs;

    private final DocumentJobRepository repository;
    private final long lockTimeoutMillis;

    public DocumentJobService(DocumentJobRepository repository, FileParsingJobRepository fileJobs,
                              @Value("${app.document-jobs.lock-timeout-ms}") long lockTimeoutMillis) {
        if (lockTimeoutMillis <= 0) {
            throw new IllegalArgumentException("문서 작업 잠금 대기 제한은 양수여야 합니다.");
        }
        this.repository = repository;
        this.fileJobs = fileJobs;
        this.lockTimeoutMillis = lockTimeoutMillis;
    }

    // 선점 정보를 커밋한 뒤에 스케줄러가 AI에 요청할 수 있도록 작업 목록을 모아서 반환한다.
    @Transactional
    public Mono<List<DocumentJobDispatch>> claimDispatches(int limit, int maxAttempts, Duration lease, Duration grace) {
        return withLockTimeout(repository.claimDispatches(limit, maxAttempts, lease, grace).collectList());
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

        return withLockTimeout(repository.lockProjectForJob(jobId)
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

    // 202보다 먼저 온 결과도 선점 이력이 있으면 반영한다. 프로젝트 상태는 파일 콜백과 독립적임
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
                                HttpStatus.CONFLICT, "파일 파싱 결과를 반영할 수 없는 상태입니다."))).then()));
    }

    private static ResponseStatusException invalidResult() {
        return new ResponseStatusException(HttpStatus.BAD_REQUEST, "문서 처리 결과와 오류 코드를 확인해 주세요.");
    }

    // true로 지정한 set_config는 현재 트랜잭션의 연결에만 적용된다.
    private <T> Mono<T> withLockTimeout(Mono<T> operation) {
        return repository.setLocalLockTimeout(lockTimeoutMillis).then(operation)
                .onErrorMap(DocumentJobService::isLockUnavailable, error -> new ResponseStatusException(
                        HttpStatus.SERVICE_UNAVAILABLE, "문서 작업을 잠시 후 다시 시도해 주세요.", error));
    }

    private static boolean isLockUnavailable(Throwable error) {
        for (Throwable cause = error; cause != null; cause = cause.getCause()) {
            if (cause instanceof R2dbcException r2dbc && "55P03".equals(r2dbc.getSqlState())) {
                return true;
            }
        }
        return false;
    }

    private Mono<Void> transitionProject(long projectId, ProjectStatus status) {
        return repository.finishProject(projectId, status)
                .filter(Boolean.TRUE::equals)
                .switchIfEmpty(Mono.error(new ResponseStatusException(
                        HttpStatus.CONFLICT, "문서 처리 중인 프로젝트가 아닙니다.")))
                .then();
    }
}
