package com.ptssam.backendapi.domain.projects.service;


import com.ptssam.backendapi.domain.personas.repository.PersonaQueryRepository;
import com.ptssam.backendapi.domain.personas.repository.PersonaQueryRepository.SessionMemberRow;
import com.ptssam.backendapi.domain.projects.dto.ProjectDashboardOverviewResponse;
import com.ptssam.backendapi.domain.projects.dto.ProjectDashboardOverviewResponse.SessionOverview;
import com.ptssam.backendapi.domain.projects.dto.ProjectSessionScore;
import com.ptssam.backendapi.domain.projects.dto.ProjectSessionSummary;
import com.ptssam.backendapi.domain.sessions.entity.SessionMode;
import com.ptssam.backendapi.domain.projects.dto.ProjectDetailResponse;
import com.ptssam.backendapi.domain.projects.dto.ProjectInfoResponse;
import com.ptssam.backendapi.domain.projects.dto.ProjectFileListItem;
import com.ptssam.backendapi.domain.projects.dto.ProjectResponse;
import com.ptssam.backendapi.domain.projects.dto.ProjectPreparationResponse;
import com.ptssam.backendapi.domain.projects.dto.ProjectSearchResponse;
import com.ptssam.backendapi.domain.projects.dto.TrashedProjectResponse;
import com.ptssam.backendapi.domain.projects.dto.UpdateProjectRequest;
import com.ptssam.backendapi.domain.projects.entity.ProjectStatus;
import com.ptssam.backendapi.domain.projects.exception.ProjectTitleConflictException;
import com.ptssam.backendapi.domain.projects.repository.ProjectFileRepository;
import com.ptssam.backendapi.domain.projects.repository.ProjectRepository;
import com.ptssam.backendapi.global.config.FileEmbeddingIndexConfiguration;
import com.ptssam.backendapi.global.config.ProjectAnalysisRetryConfiguration;
import lombok.RequiredArgsConstructor;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Isolation;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Mono;
import tools.jackson.databind.ObjectMapper;

import java.time.Instant;
import java.time.LocalDate;
import java.time.LocalTime;
import java.time.OffsetDateTime;
import java.time.ZoneId;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.stream.Collectors;

@Service
@RequiredArgsConstructor
public class ProjectService {

    private static final ZoneId PRESENTATION_ZONE = ZoneId.of("Asia/Seoul");

    // 서울 정오는 UTC로도 같은 날짜다. 하한은 R2DBC가 -infinity로 변환하지 않는 첫날, 상한은 PostgreSQL 기준이다.
    private static final Instant FIRST_PRESENTATION_DAY = LocalDate.of(-4712, 1, 1)
            .atStartOfDay(PRESENTATION_ZONE).toInstant();
    private static final Instant END_PRESENTATION_DAY = LocalDate.of(294277, 1, 1)
            .atStartOfDay(PRESENTATION_ZONE).toInstant();

    private final ProjectRepository projectRepository;
    private final PreparationProgressReader progress;
    private final ProjectFileRepository projectFileRepository;
    private final PersonaQueryRepository personaQueryRepository;
    private final ObjectMapper objectMapper;
    private final FileEmbeddingIndexConfiguration fileEmbeddingIndex;
    private final ProjectAnalysisRetryConfiguration analysisRetry;

    // 프로젝트를 UPLOADING 상태로 만든다. 발표일이 있으면 한국시간 기준 해당 날짜의 정오를 저장한다.
    public Mono<Long> create(long userId, String title, OffsetDateTime presentationAt) {
        return projectRepository.insert(userId, title.strip(), presentationNoon(presentationAt))
                .onErrorMap(ProjectTitleConflictException.class, ProjectService::mapTitleConflict)
                .switchIfEmpty(Mono.error(new ResponseStatusException(
                        HttpStatus.UNAUTHORIZED,"활성 사용자 계정이 필요합니다.")
                ));
    }

    // 소유자의 활성 프로젝트만 수정한다. 분석 상태와 연습 기록에 관계없이 수정할 수 있다.
    public Mono<ProjectInfoResponse> update(long userId, long projectId, UpdateProjectRequest request) {
        return projectRepository.updateInfo(userId, projectId, request.title(),
                        request.hasPresentationAt(), presentationNoon(request.presentationAt()))
                .onErrorMap(ProjectTitleConflictException.class, ProjectService::mapTitleConflict)
                .switchIfEmpty(Mono.error(new ResponseStatusException(
                        HttpStatus.NOT_FOUND, "프로젝트를 찾을 수 없습니다.")));
    }

    // 소유자의 활성 프로젝트만 소프트 삭제한다. 파일과 세션은 복구를 위해 보존한다.
    public Mono<Void> delete(long userId, long projectId) {
        return projectRepository.softDelete(userId, projectId)
                .filter(count -> count == 1)
                .switchIfEmpty(Mono.error(new ResponseStatusException(
                        HttpStatus.NOT_FOUND, "프로젝트를 찾을 수 없습니다.")))
                .then();
    }

    // 내 프로젝트의 삭제 시각을 비운다. 복구 요청을 다시 보내도 같은 프로젝트를 반환한다.
    public Mono<ProjectResponse> restore(long userId, long projectId) {
        return projectRepository.restore(userId, projectId)
                .onErrorMap(ProjectTitleConflictException.class, ProjectService::mapTitleConflict)
                .switchIfEmpty(Mono.error(new ResponseStatusException(
                        HttpStatus.NOT_FOUND, "프로젝트를 찾을 수 없습니다.")));
    }

    private static ResponseStatusException mapTitleConflict(ProjectTitleConflictException error) {
        return new ResponseStatusException(HttpStatus.CONFLICT, "같은 이름의 제안이 이미 있습니다.", error);
    }

    // 휴지통 페이지 크기를 제한하고, 개수와 무관하게 삭제 시각과 ID로 정렬한다.
    public Mono<List<TrashedProjectResponse>> listTrash(long userId, int page, int size) {
        if (page < 0 || size < 1 || size > 100) {
            return Mono.error(new ResponseStatusException(HttpStatus.BAD_REQUEST, "페이지 범위가 올바르지 않습니다."));
        }
        return projectRepository.findTrashedOwned(userId, (long) page * size, size).collectList();
    }

    private static OffsetDateTime presentationNoon(OffsetDateTime value) {
        if (value == null) {
            return null;
        }
        Instant instant = value.toInstant();
        if (instant.isBefore(FIRST_PRESENTATION_DAY) || !instant.isBefore(END_PRESENTATION_DAY)) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "저장할 수 없는 발표 예정일입니다.");
        }
        return value.atZoneSameInstant(PRESENTATION_ZONE).toLocalDate()
                .atTime(LocalTime.NOON).atZone(PRESENTATION_ZONE).toOffsetDateTime();
    }

    // RFP와 제안서가 각각 1개 이상 저장되면 분석을 요청할 수 있다.
    // 예상 Q&A와 발표자료는 선택이지만, 등록 중인 파일은 모두 업로드가 끝나야 한다.
    // 프로젝트를 PROCESSING으로 바꾸고 PENDING 작업을 같은 트랜잭션에 저장한다.
    @Transactional(isolation = Isolation.READ_COMMITTED)
    public Mono<ProjectStatus> completeUploads(long userId, long projectId) {
        return completeUploads(userId, projectId, null);
    }

    @Transactional(isolation = Isolation.READ_COMMITTED)
    public Mono<ProjectStatus> completeUploads(long userId, long projectId, Long analysisAttempt) {
        return projectRepository.lockOwnedStatus(projectId, userId)
                .switchIfEmpty(Mono.error(new ResponseStatusException(
                        HttpStatus.NOT_FOUND, "프로젝트를 찾을 수 없습니다.")))
                .flatMap(status -> switch (status) {
                    case UPLOADING -> projectRepository.startProcessing(projectId, analysisAttempt)
                            .switchIfEmpty(Mono.error(new ResponseStatusException(
                                    HttpStatus.CONFLICT, "필수 파일, 진행 중인 업로드 또는 분석 회차를 확인해 주세요.")))
                            .delayUntil(started -> projectRepository.retireFailedSubmission(projectId));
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
        return projectRepository.findAllOwned(userId, fileEmbeddingIndex.enabled()).collectList().flatMap(progress::read);
    }

    public Mono<List<ProjectPreparationResponse>> listProgress(long userId, List<Long> ids) {
        if (ids.isEmpty() || ids.size() > 50 || ids.stream().anyMatch(id -> id == null || id < 1)) {
            return Mono.error(new ResponseStatusException(HttpStatus.BAD_REQUEST, "프로젝트 ID를 1~50개 지정해 주세요."));
        }
        return projectRepository.findOwnedProgress(userId, ids, fileEmbeddingIndex.enabled()).collectList()
                .flatMap(progress::read);
    }

    // 내 프로젝트의 기본 정보와 문서 분석 상태를 조회한다.
    public Mono<ProjectDetailResponse> getDetail(long userId, long projectId) {
        return projectRepository.findOwnedDetail(projectId, userId, analysisRetry.enabled(), fileEmbeddingIndex.enabled())
                .flatMap(progress::readOne)
                .switchIfEmpty(Mono.error(new ResponseStatusException(
                        HttpStatus.NOT_FOUND, "프로젝트를 찾을 수 없습니다.")));
    }

    // 내 프로젝트에 완료된 회차가 없으면 빈 목록, 프로젝트에 접근할 수 없으면 404를 반환한다.
    public Mono<List<ProjectSessionSummary>> listSessions(long userId, long projectId, SessionMode mode) {
        return projectRepository.findSessionHistory(projectId, userId, mode)
                .switchIfEmpty(Mono.error(new ResponseStatusException(
                        HttpStatus.NOT_FOUND, "프로젝트를 찾을 수 없습니다.")));
    }

    // 평가 완료 회차의 요약 점수 목록. 회차가 없으면 빈 목록, 프로젝트에 접근할 수 없으면 404를 반환한다.
    public Mono<List<ProjectSessionScore>> listSessionScores(long userId, long projectId, SessionMode mode) {
        return projectRepository.findSessionScores(projectId, userId, mode)
                .switchIfEmpty(Mono.error(new ResponseStatusException(
                        HttpStatus.NOT_FOUND, "프로젝트를 찾을 수 없습니다.")));
    }

    // 대시보드 '종합' 탭용 단건 조회: 평가 완료 회차의 보고서 원문과 참여 심사위원 구성을 배치 쿼리 2회로 묶어 반환한다.
    public Mono<ProjectDashboardOverviewResponse> getDashboardOverview(long userId, long projectId) {
        return projectRepository.findDashboardOverviewSessions(projectId, userId)
                .switchIfEmpty(Mono.error(new ResponseStatusException(
                        HttpStatus.NOT_FOUND, "프로젝트를 찾을 수 없습니다.")))
                .flatMap(rows -> {
                    if (rows.isEmpty()) {
                        return Mono.just(new ProjectDashboardOverviewResponse(Long.toString(projectId), List.of(), Map.of(), Map.of()));
                    }
                    List<Long> sessionIds = rows.stream().map(ProjectRepository.DashboardOverviewSessionRow::sessionId).toList();
                    Mono<List<SessionMemberRow>> membersMono = personaQueryRepository
                            .findSessionMembersBySessionIds(projectId, userId, sessionIds).collectList();
                    Mono<Map<String, String>> fieldsMono = projectRepository.findProjectPersonaFieldNames(projectId, userId);
                    Mono<Map<String, String>> topicsMono = projectRepository.findProjectQuestionTopics(projectId, userId);
                    return Mono.zip(membersMono, fieldsMono, topicsMono)
                            .map(tuple -> {
                                List<SessionMemberRow> memberRows = tuple.getT1();
                                Map<String, String> personaFields = tuple.getT2();
                                Map<String, String> questionTopics = tuple.getT3();
                                Map<Long, List<SessionMemberRow>> bySession = memberRows.stream()
                                        .collect(Collectors.groupingBy(SessionMemberRow::sessionId, LinkedHashMap::new, Collectors.toList()));
                                List<SessionOverview> sessions = rows.stream().map(row -> {
                                    List<SessionMemberRow> members = bySession.getOrDefault(row.sessionId(), List.of());
                                    var personas = members.stream().map(SessionMemberRow::member).filter(Objects::nonNull).toList();
                                    var participants = members.stream()
                                            .filter(m -> m.participated() && m.member() != null)
                                            .map(m -> m.member().personaId())
                                            .toList();
                                    var reportNode = row.reportJson() == null ? null : objectMapper.readTree(row.reportJson());
                                    return new SessionOverview(Long.toString(row.sessionId()), row.mode(), row.roundNumber(),
                                            row.startedAt(), row.endedAt(), row.completedAt(), row.reportVersion(),
                                            reportNode, personas, participants);
                                }).toList();
                                return new ProjectDashboardOverviewResponse(Long.toString(projectId), sessions, personaFields, questionTopics);
                            });
                });
    }

    // 파일 정보는 DB에서 조회한다. 내 프로젝트에 파일이 없으면 빈 목록, 접근할 수 없으면 404로 처리한다.
    public Mono<List<ProjectFileListItem>> listFiles(long userId, long projectId) {
        return projectFileRepository.findAllOwned(projectId, userId)
                .switchIfEmpty(Mono.error(new ResponseStatusException(
                        HttpStatus.NOT_FOUND, "프로젝트를 찾을 수 없습니다.")));
    }
}
