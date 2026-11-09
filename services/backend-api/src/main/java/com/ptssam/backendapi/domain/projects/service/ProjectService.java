package com.ptssam.backendapi.domain.projects.service;


import com.ptssam.backendapi.domain.projects.dto.ProjectSearchResponse;
import com.ptssam.backendapi.domain.projects.entity.ProjectStatus;
import com.ptssam.backendapi.domain.projects.repository.ProjectRepository;
import lombok.RequiredArgsConstructor;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Isolation;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Mono;

import java.util.List;

@Service
@RequiredArgsConstructor
public class ProjectService {

    private final ProjectRepository projectRepository;

    public Mono<Long> create(long userId, String title){
        return projectRepository.insert(userId, title.strip())
                .switchIfEmpty(Mono.error(new ResponseStatusException(
                        HttpStatus.UNAUTHORIZED,"활성 사용자 계정이 필요합니다.")
                ));
    }

    // 업로드 상태 확인과 프로젝트 전환이 끝날 때까지 프로젝트 행 잠금을 유지한다.
    @Transactional(isolation = Isolation.READ_COMMITTED)
    public Mono<ProjectStatus> completeUploads(long userId, long projectId) {
        return projectRepository.lockOwnedStatus(projectId, userId)
                .switchIfEmpty(Mono.error(new ResponseStatusException(
                        HttpStatus.NOT_FOUND, "프로젝트를 찾을 수 없습니다.")))
                .flatMap(status -> switch (status) {
                    case UPLOADING -> projectRepository.startProcessing(projectId)
                            .switchIfEmpty(Mono.error(new ResponseStatusException(
                                    HttpStatus.CONFLICT, "필수 파일과 진행 중인 업로드를 확인해 주세요.")));
                    case PROCESSING, READY -> Mono.just(status);
                    case FAILED -> Mono.error(new ResponseStatusException(
                            HttpStatus.CONFLICT, "업로드가 실패한 프로젝트입니다."));
                });
    }

    public Mono<List<ProjectSearchResponse>> list(long userId) {
        return projectRepository.findAllOwned(userId).collectList();
    }
}
