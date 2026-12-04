package com.ptssam.backendapi.domain.projects.controller;


import com.ptssam.backendapi.domain.projects.dto.ProjectDashboardOverviewResponse;
import com.ptssam.backendapi.domain.projects.dto.ProjectSessionScore;
import com.ptssam.backendapi.domain.projects.dto.ProjectSessionSummary;
import com.ptssam.backendapi.domain.sessions.entity.SessionMode;
import com.ptssam.backendapi.domain.projects.dto.CreateProjectRequest;
import com.ptssam.backendapi.domain.projects.dto.ProjectAnalysisResponse;
import com.ptssam.backendapi.domain.projects.dto.ProjectDetailResponse;
import com.ptssam.backendapi.domain.projects.dto.ProjectInfoResponse;
import com.ptssam.backendapi.domain.projects.dto.ProjectFileListItem;
import com.ptssam.backendapi.domain.projects.dto.ProjectResponse;
import com.ptssam.backendapi.domain.projects.dto.ProjectPreparationResponse;
import com.ptssam.backendapi.domain.projects.dto.ProjectSearchResponse;
import com.ptssam.backendapi.domain.projects.dto.RepairProjectFilesRequest;
import com.ptssam.backendapi.domain.projects.dto.RetryProjectRequest;
import com.ptssam.backendapi.domain.projects.dto.TrashedProjectResponse;
import com.ptssam.backendapi.domain.projects.dto.UpdateProjectRequest;
import com.ptssam.backendapi.domain.projects.entity.ProjectStatus;
import com.ptssam.backendapi.domain.projects.service.ProjectAnalysisRetryService;
import com.ptssam.backendapi.domain.projects.service.ProjectService;
import com.ptssam.backendapi.global.response.ApiResponse;
import jakarta.validation.Valid;
import lombok.RequiredArgsConstructor;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.web.bind.annotation.*;
import reactor.core.publisher.Mono;

import java.util.List;

@RestController
@RequiredArgsConstructor
public class ProjectController {

    private final ProjectService projectService;
    private final ProjectAnalysisRetryService analysisRetry;

    // 제목과 발표일로 프로젝트를 만들고, 파일 업로드에 사용할 프로젝트 ID를 반환한다.
    @PostMapping("/project")
    public Mono<ResponseEntity<ApiResponse<ProjectResponse>>> create(
            @AuthenticationPrincipal Long userId,
            @Valid @RequestBody CreateProjectRequest request
            ){
        return projectService.create(userId, request.title(), request.presentationAt())
                .map(id -> ApiResponse.respond(
                        HttpStatus.CREATED,
                        "프로젝트를 생성했습니다",
                        new ProjectResponse(id.toString(), ProjectStatus.UPLOADING)
                ));
    }

    // 프로젝트 수정 화면에서 보낸 이름·발표 예정일을 저장한다.
    @PatchMapping("/project/{projectId}")
    public Mono<ResponseEntity<ApiResponse<ProjectInfoResponse>>> update(
            @AuthenticationPrincipal Long userId, @PathVariable("projectId") long projectId,
            @RequestBody UpdateProjectRequest request) {
        return projectService.update(userId, projectId, request)
                .map(project -> ApiResponse.respond(HttpStatus.OK, "프로젝트 정보를 수정했습니다.", project));
    }

    // 내 프로젝트를 목록에서 숨기고 휴지통 복구에 필요한 기록은 보존한다.
    @DeleteMapping("/project/{projectId}")
    public Mono<ResponseEntity<ApiResponse<Void>>> delete(
            @AuthenticationPrincipal Long userId, @PathVariable("projectId") long projectId) {
        return projectService.delete(userId, projectId)
                .thenReturn(ApiResponse.respond(HttpStatus.OK, "프로젝트를 삭제했습니다.", null));
    }

    // 휴지통에서 선택한 내 프로젝트를 기존 상태로 복구한다.
    @PostMapping("/project/{projectId}/restore")
    public Mono<ResponseEntity<ApiResponse<ProjectResponse>>> restore(
            @AuthenticationPrincipal Long userId, @PathVariable("projectId") long projectId) {
        return projectService.restore(userId, projectId)
                .map(project -> ApiResponse.respond(HttpStatus.OK, "프로젝트를 복구했습니다.", project));
    }

    // 파일 업로드가 끝나면 문서 분석 작업을 등록하고 프로젝트 상태를 반환한다.
    @PostMapping("/project/{projectId}/complete")
    public Mono<ResponseEntity<ApiResponse<ProjectResponse>>> completeUploads(
            @AuthenticationPrincipal Long userId,
            @PathVariable("projectId") long projectId,
            @RequestParam(value = "analysisAttempt", required = false) Long analysisAttempt) {
        return projectService.completeUploads(userId, projectId, analysisAttempt)
                .map(status -> ApiResponse.respond(
                        HttpStatus.OK,
                        "프로젝트 업로드를 완료했습니다.",
                        new ProjectResponse(Long.toString(projectId), status)));
    }

    // 실패한 분석 회차를 다시 시작한다. 같은 요청을 받으면 현재 회차의 상태를 반환한다.
    @PostMapping("/project/{projectId}/retry")
    public Mono<ResponseEntity<ApiResponse<ProjectAnalysisResponse>>> retryAnalysis(
            @AuthenticationPrincipal Long userId,
            @PathVariable("projectId") long projectId,
            @Valid @RequestBody RetryProjectRequest request) {
        return analysisRetry.retry(userId, projectId, request.analysisAttempt())
                .map(result -> ApiResponse.respond(
                        result.status() == ProjectStatus.PROCESSING ? HttpStatus.ACCEPTED : HttpStatus.OK,
                        "프로젝트 분석 상태를 확인했습니다.", result));
    }

    // 제안 수정에서 실패 파일을 취소하고, 같은 프로젝트에서 다시 자료를 등록할 수 있게 한다.
    @PostMapping("/project/{projectId}/repair-files")
    public Mono<ResponseEntity<ApiResponse<ProjectAnalysisResponse>>> repairFiles(
            @AuthenticationPrincipal Long userId, @PathVariable("projectId") long projectId,
            @Valid @RequestBody RepairProjectFilesRequest request) {
        return analysisRetry.repairFiles(userId, projectId, request.analysisAttempt(), request.fileIds())
                .map(result -> ApiResponse.respond(HttpStatus.OK, "실패한 자료를 취소했습니다.", result));
    }

    // 로그인한 사용자의 프로젝트 목록을 최신 생성 순으로 반환한다.
    @GetMapping("/projects")
    public Mono<ResponseEntity<ApiResponse<List<ProjectSearchResponse>>>> list(
            @AuthenticationPrincipal Long userId) {
        return projectService.list(userId)
                .map(projects -> ApiResponse.respond(
                        HttpStatus.OK, "프로젝트 목록을 조회했습니다.", projects));
    }

    @GetMapping("/projects/preparation-progress")
    public Mono<ResponseEntity<ApiResponse<List<ProjectPreparationResponse>>>> preparationProgress(
            @AuthenticationPrincipal Long userId, @RequestParam("ids") List<Long> ids) {
        return projectService.listProgress(userId, ids)
                .map(rows -> ApiResponse.respond(HttpStatus.OK, "프로젝트 준비 진행률을 조회했습니다.", rows));
    }

    // 로그인한 사용자의 삭제 프로젝트를 최근 삭제순으로 반환한다.
    @GetMapping("/projects/trash")
    public Mono<ResponseEntity<ApiResponse<List<TrashedProjectResponse>>>> listTrash(
            @AuthenticationPrincipal Long userId,
            @RequestParam(name = "page", defaultValue = "0") int page,
            @RequestParam(name = "size", defaultValue = "20") int size) {
        return projectService.listTrash(userId, page, size)
                .map(projects -> ApiResponse.respond(HttpStatus.OK, "휴지통을 조회했습니다.", projects));
    }

    // 연습·실전 기록 탭에 표시할 평가 완료 회차를 최신순으로 반환한다.
    @GetMapping("/project/{projectId}/sessions")
    public Mono<ResponseEntity<ApiResponse<List<ProjectSessionSummary>>>> listSessions(
            @AuthenticationPrincipal Long userId, @PathVariable("projectId") long projectId,
            @RequestParam(name = "mode", required = false) SessionMode mode) {
        return projectService.listSessions(userId, projectId, mode)
                .map(rows -> ApiResponse.respond(HttpStatus.OK, "프로젝트 세션 이력을 조회했습니다.", rows));
    }

    // 대시보드·누적 보고서에 쓸 평가 완료 회차와 보고서 요약 점수를 최신순으로 반환한다.
    @GetMapping("/project/{projectId}/session-scores")
    public Mono<ResponseEntity<ApiResponse<List<ProjectSessionScore>>>> listSessionScores(
            @AuthenticationPrincipal Long userId, @PathVariable("projectId") long projectId,
            @RequestParam(name = "mode", required = false) SessionMode mode) {
        return projectService.listSessionScores(userId, projectId, mode)
                .map(rows -> ApiResponse.respond(HttpStatus.OK, "프로젝트 회차 점수를 조회했습니다.", rows));
    }

    // 대시보드 '종합' 탭용 단건 조회: 평가 완료 회차별 보고서와 참여 위원 구성을 함께 반환한다.
    @GetMapping("/project/{projectId}/dashboard-overview")
    public Mono<ResponseEntity<ApiResponse<ProjectDashboardOverviewResponse>>> dashboardOverview(
            @AuthenticationPrincipal Long userId, @PathVariable("projectId") long projectId) {
        return projectService.getDashboardOverview(userId, projectId)
                .map(overview -> ApiResponse.respond(HttpStatus.OK, "프로젝트 대시보드 종합 정보를 조회했습니다.", overview));
    }

    // 내 프로젝트에 등록된 파일의 업로드 상태와 파일별 파싱 결과를 반환한다.
    @GetMapping("/project/{projectId}/files")
    public Mono<ResponseEntity<ApiResponse<List<ProjectFileListItem>>>> listFiles(
            @AuthenticationPrincipal Long userId,
            @PathVariable("projectId") long projectId) {
        return projectService.listFiles(userId, projectId)
                .map(files -> ApiResponse.respond(
                        HttpStatus.OK, "프로젝트 파일 목록을 조회했습니다.", files));
    }

    // 내 프로젝트의 기본 정보와 문서 분석 상태를 함께 조회한다.
    @GetMapping("/project/{projectId}")
    public Mono<ResponseEntity<ApiResponse<ProjectDetailResponse>>> detail(
            @AuthenticationPrincipal Long userId, @PathVariable("projectId") long projectId) {
        return projectService.getDetail(userId, projectId)
                .map(project -> ApiResponse.respond(HttpStatus.OK, "프로젝트를 조회했습니다.", project));
    }
}

