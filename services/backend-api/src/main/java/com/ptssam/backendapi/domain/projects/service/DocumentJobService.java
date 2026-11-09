package com.ptssam.backendapi.domain.projects.service;

import com.ptssam.backendapi.domain.projects.dto.DocumentJobResponse;
import com.ptssam.backendapi.domain.projects.dto.DocumentJobResult;
import com.ptssam.backendapi.domain.projects.entity.ProjectStatus;
import com.ptssam.backendapi.domain.projects.repository.DocumentJobRepository;
import lombok.RequiredArgsConstructor;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Mono;

import java.util.UUID;

@Service
@RequiredArgsConstructor
public class DocumentJobService {

    private final DocumentJobRepository repository;

    // 소유한 프로젝트의 분석 상태를 조회한다. 업로드 중이면 분석 작업이 아직 없을 수 있다.
    public Mono<DocumentJobResponse> getStatus(long userId, long projectId) {
        return repository.findOwned(projectId, userId)
                .switchIfEmpty(Mono.error(new ResponseStatusException(HttpStatus.NOT_FOUND, "프로젝트를 찾을 수 없습니다.")));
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
                                return repository.finishProject(projectId, projectStatus)
                                        .filter(Boolean.TRUE::equals)
                                        .switchIfEmpty(Mono.error(new ResponseStatusException(
                                                HttpStatus.CONFLICT, "문서 처리 중인 프로젝트가 아닙니다.")))
                                        .then();
                            }
                            return repository.findResult(jobId)
                                    .filter(result::equals)
                                    .switchIfEmpty(Mono.error(new ResponseStatusException(
                                            HttpStatus.CONFLICT, "문서 처리 결과를 반영할 수 없는 상태입니다.")))
                                    .then();
                        }));
    }
}
