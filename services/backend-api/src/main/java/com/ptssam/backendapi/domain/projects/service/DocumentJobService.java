package com.ptssam.backendapi.domain.projects.service;

import com.ptssam.backendapi.domain.projects.dto.DocumentJobDispatch;
import com.ptssam.backendapi.domain.projects.dto.DocumentJobResult;
import com.ptssam.backendapi.domain.projects.entity.ProjectStatus;
import com.ptssam.backendapi.domain.projects.repository.DocumentJobRepository;
import lombok.RequiredArgsConstructor;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Mono;

import java.time.Duration;
import java.util.List;
import java.util.UUID;

@Service
@RequiredArgsConstructor
public class DocumentJobService {

    private final DocumentJobRepository repository;

    // 선점 정보를 커밋한 뒤에 스케줄러가 AI에 요청할 수 있도록 작업 목록을 모아서 반환한다.
    @Transactional
    public Mono<List<DocumentJobDispatch>> claimDispatches(int limit, int maxAttempts, Duration lease, Duration grace) {
        return repository.claimDispatches(limit, maxAttempts, lease, grace).collectList();
    }

    // 워커 콜백과 같은 순서로 프로젝트를 잠그고, 현재 시도에 한해 두 상태를 함께 실패로 바꾼다.
    @Transactional
    public Mono<Void> failDispatch(UUID jobId, int attempt, String errorCode, boolean onlyIfDue) {
        return repository.lockProjectForJob(jobId)
                .flatMap(projectId -> repository.failDispatch(jobId, attempt, errorCode, onlyIfDue)
                        .filter(Boolean.TRUE::equals)
                        .flatMap(updated -> transitionProject(projectId, ProjectStatus.FAILED)));
    }

    // 작업과 프로젝트의 상태를 함께 바꾼다. 이미 반영한 동일한 결과는 성공으로 응답한다.
    @Transactional
    public Mono<Void> applyResult(UUID jobId, DocumentJobResult result) {
        ProjectStatus projectStatus = switch (result.status()) {
            case SUCCEEDED -> result.errorCode() == null ? ProjectStatus.READY : null;
            case FAILED -> result.errorCode() != null ? ProjectStatus.FAILED : null;
            default -> null;
        };
        if (projectStatus == null) {
            return Mono.error(new ResponseStatusException(HttpStatus.BAD_REQUEST, "문서 처리 결과와 오류 코드를 확인해 주세요."));
        }

        return repository.lockProjectForJob(jobId)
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
                        }));
    }

    private Mono<Void> transitionProject(long projectId, ProjectStatus status) {
        return repository.finishProject(projectId, status)
                .filter(Boolean.TRUE::equals)
                .switchIfEmpty(Mono.error(new ResponseStatusException(
                        HttpStatus.CONFLICT, "문서 처리 중인 프로젝트가 아닙니다.")))
                .then();
    }
}
