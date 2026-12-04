package com.ptssam.backendapi.domain.projects.service;

import com.ptssam.backendapi.domain.projects.dto.ProjectAnalysisResponse;
import com.ptssam.backendapi.domain.projects.dto.ProjectAnalysisRetryState;
import com.ptssam.backendapi.domain.projects.entity.ProjectStatus;
import com.ptssam.backendapi.domain.projects.repository.ProjectAnalysisRetryRepository;
import com.ptssam.backendapi.domain.projects.repository.ProjectFileRepository;
import com.ptssam.backendapi.global.config.FileEmbeddingIndexConfiguration;
import com.ptssam.backendapi.global.config.ProjectAnalysisRetryConfiguration;
import com.ptssam.backendapi.global.db.JobLockTimeout;
import lombok.RequiredArgsConstructor;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Isolation;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

import java.util.List;
import java.util.Set;
import java.util.UUID;

@Service
@RequiredArgsConstructor
public class ProjectAnalysisRetryService {
    private final ProjectAnalysisRetryRepository retries;
    private final ProjectFileRepository files;
    private final FileEmbeddingIndexConfiguration index;
    private final ProjectAnalysisRetryConfiguration configuration;
    private final JobLockTimeout lockTimeout;

    // 같은 실패 회차를 두 번 보내도 이미 시작한 회차의 상태만 반환한다.
    @Transactional(isolation = Isolation.READ_COMMITTED)
    public Mono<ProjectAnalysisResponse> retry(long userId, long projectId, long requestedAttempt) {
        if (!configuration.enabled()) {
            return Mono.error(new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE, "프로젝트 분석 재시도가 비활성화되어 있습니다."));
        }
        return lockTimeout.apply(retries.lockOwned(projectId, userId)
                .switchIfEmpty(Mono.error(new ResponseStatusException(HttpStatus.NOT_FOUND, "프로젝트를 찾을 수 없습니다.")))
                .flatMap(state -> retryLocked(projectId, requestedAttempt, state)),
                "문서 분석을 잠시 후 다시 요청해 주세요.");
    }

    private Mono<ProjectAnalysisResponse> retryLocked(long projectId, long requestedAttempt, ProjectAnalysisRetryState state) {
        var id = Long.toString(projectId);
        if (requestedAttempt == state.attempt() - 1) {
            return Mono.just(new ProjectAnalysisResponse(id, state.status(), state.attempt()));
        }
        if (requestedAttempt != state.attempt() || state.status() != ProjectStatus.FAILED) {
            return Mono.error(conflict());
        }
        Mono<Long> reserved;
        if (state.failedDocumentJob() != null) {
            reserved = retryDocument(state.failedDocumentJob());
        } else if (state.failedPersonaJob() != null) {
            reserved = retries.retryPersona(state.failedPersonaJob());
        } else {
            return Mono.error(conflict());
        }
        return reserved.filter(count -> count == 1)
                .switchIfEmpty(Mono.error(conflict()))
                .then(retries.startRetry(projectId, state.attempt()))
                .switchIfEmpty(Mono.error(conflict()))
                .map(attempt -> new ProjectAnalysisResponse(id, ProjectStatus.PROCESSING, attempt));
    }

    private Mono<Long> retryDocument(UUID jobId) {
        boolean indexEnabled = index.enabled();
        return retries.findDocumentRetryBlocker(jobId, indexEnabled)
                .flatMap(code -> Mono.<Long>error(new ResponseStatusException(HttpStatus.CONFLICT,
                        "EXPECTED_QA_FORMAT_INVALID".equals(code)
                                ? "제안 수정에서 예상 Q&A 형식을 고친 파일로 교체해 주세요."
                                : "분석 결과가 너무 큽니다. 제안 수정에서 더 작은 파일로 교체해 주세요.")))
                .switchIfEmpty(Mono.defer(() -> retries.retryFiles(jobId, indexEnabled).then(retries.retryDocument(jobId))));
    }

    // 제출 작업을 닫고 실패 파일만 취소한다. 성공한 파일과 처리 결과는 그대로 사용한다.
    @Transactional(isolation = Isolation.READ_COMMITTED)
    public Mono<ProjectAnalysisResponse> repairFiles(long userId, long projectId, long requestedAttempt, List<Long> fileIds) {
        Set<Long> requestedFiles = Set.copyOf(fileIds);
        if (requestedFiles.size() != fileIds.size()) {
            return Mono.error(new ResponseStatusException(HttpStatus.BAD_REQUEST, "같은 파일 ID를 한 번만 지정해 주세요."));
        }
        return lockTimeout.apply(retries.lockOwned(projectId, userId)
                .switchIfEmpty(Mono.error(new ResponseStatusException(
                        HttpStatus.NOT_FOUND, "프로젝트를 찾을 수 없습니다.")))
                .flatMap(state -> repairLocked(projectId, requestedAttempt, requestedFiles, state))
                .map(attempt -> new ProjectAnalysisResponse(Long.toString(projectId), ProjectStatus.UPLOADING, attempt)),
                "제안 자료 수정을 잠시 후 다시 요청해 주세요.");
    }

    private Mono<Long> repairLocked(long projectId, long requestedAttempt, Set<Long> requestedFiles,
                                     ProjectAnalysisRetryState state) {
        if (state.status() == ProjectStatus.UPLOADING && requestedAttempt == state.attempt() - 1) {
            return retries.findCanceledSubmissionFileIds(projectId).collectList()
                    .filter(canceled -> Set.copyOf(canceled).equals(requestedFiles))
                    .switchIfEmpty(Mono.error(repairConflict()))
                    .thenReturn(state.attempt());
        }
        if (state.status() != ProjectStatus.FAILED || requestedAttempt != state.attempt()) {
            return Mono.error(repairConflict());
        }
        return retries.findRepairFileIds(projectId, index.enabled()).collectList()
                .filter(failed -> Set.copyOf(failed).equals(requestedFiles))
                .switchIfEmpty(Mono.error(repairConflict()))
                .flatMapMany(failed -> Flux.fromIterable(failed))
                .concatMap(fileId -> files.cancelFile(projectId, fileId)
                        .filter(count -> count == 1)
                        .switchIfEmpty(Mono.error(repairConflict()))
                        .then(files.deleteParsingJob(projectId, fileId)))
                .then(retries.reopenUploads(projectId, requestedAttempt))
                .switchIfEmpty(Mono.error(repairConflict()));
    }

    private static ResponseStatusException repairConflict() {
        return new ResponseStatusException(HttpStatus.CONFLICT,
                "수정할 수 있는 분석 회차나 실패 파일이 달라졌습니다. 제안을 다시 열어 주세요.");
    }

    private static ResponseStatusException conflict() {
        return new ResponseStatusException(HttpStatus.CONFLICT, "재시도할 수 있는 분석 회차가 아닙니다.");
    }
}
