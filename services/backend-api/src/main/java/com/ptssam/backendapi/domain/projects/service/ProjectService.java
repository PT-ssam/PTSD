package com.ptssam.backendapi.domain.projects.service;


import com.ptssam.backendapi.domain.projects.dto.ProjectDetailResponse;
import com.ptssam.backendapi.domain.projects.dto.ProjectFileListItem;
import com.ptssam.backendapi.domain.projects.dto.ProjectSearchResponse;
import com.ptssam.backendapi.domain.projects.entity.ProjectStatus;
import com.ptssam.backendapi.domain.projects.repository.ProjectFileRepository;
import com.ptssam.backendapi.domain.projects.repository.ProjectRepository;
import lombok.RequiredArgsConstructor;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Isolation;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Mono;

import java.time.LocalTime;
import java.time.OffsetDateTime;
import java.time.ZoneId;
import java.util.List;

@Service
@RequiredArgsConstructor
public class ProjectService {

    private static final ZoneId PRESENTATION_ZONE = ZoneId.of("Asia/Seoul");

    private final ProjectRepository projectRepository;
    private final ProjectFileRepository projectFileRepository;

    // 프로젝트를 UPLOADING 상태로 만든다. 발표일이 있으면 한국시간 기준 해당 날짜의 정오를 저장한다.
    public Mono<Long> create(long userId, String title, OffsetDateTime presentationAt) {
        OffsetDateTime noon = presentationAt == null ? null : presentationAt
                .atZoneSameInstant(PRESENTATION_ZONE).toLocalDate().atTime(LocalTime.NOON)
                .atZone(PRESENTATION_ZONE).toOffsetDateTime();
        return projectRepository.insert(userId, title.strip(), noon)
                .switchIfEmpty(Mono.error(new ResponseStatusException(
                        HttpStatus.UNAUTHORIZED,"활성 사용자 계정이 필요합니다.")
                ));
    }

    // RFP 1개 이상과 제안서 1개가 저장되면 분석을 요청할 수 있다.
    // 예상 Q&A와 발표자료는 선택이지만, 등록 중인 파일은 모두 업로드가 끝나야 한다.
    // 프로젝트를 PROCESSING으로 바꾸고 PENDING 작업을 같은 트랜잭션에 저장한다.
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
                })
                .flatMap(status -> {
                    if (status != ProjectStatus.PROCESSING) {
                        return Mono.just(status);
                    }
                    return projectRepository.ensureDocumentJob(projectId)
                            .filter(Boolean.TRUE::equals)
                            .switchIfEmpty(Mono.error(new ResponseStatusException(
                                    HttpStatus.CONFLICT, "문서 처리에 필요한 파일을 확인해 주세요.")))
                            .thenReturn(status);
                });
    }

    // 삭제되지 않은 내 프로젝트의 상태와 발표일을 함께 조회한다.
    public Mono<List<ProjectSearchResponse>> list(long userId) {
        return projectRepository.findAllOwned(userId).collectList();
    }

    // 내 프로젝트의 기본 정보와 문서 분석 상태를 조회한다.
    public Mono<ProjectDetailResponse> getDetail(long userId, long projectId) {
        return projectRepository.findOwnedDetail(projectId, userId)
                .switchIfEmpty(Mono.error(new ResponseStatusException(
                        HttpStatus.NOT_FOUND, "프로젝트를 찾을 수 없습니다.")));
    }

    // 파일 정보는 DB에서 조회한다. 내 프로젝트에 파일이 없으면 빈 목록, 접근할 수 없으면 404로 처리한다.
    public Mono<List<ProjectFileListItem>> listFiles(long userId, long projectId) {
        return projectFileRepository.findAllOwned(projectId, userId)
                .switchIfEmpty(Mono.error(new ResponseStatusException(
                        HttpStatus.NOT_FOUND, "프로젝트를 찾을 수 없습니다.")));
    }
}
