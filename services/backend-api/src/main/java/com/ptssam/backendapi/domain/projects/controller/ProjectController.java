package com.ptssam.backendapi.domain.projects.controller;


import com.ptssam.backendapi.domain.projects.dto.CreateProjectRequest;
import com.ptssam.backendapi.domain.projects.dto.ProjectResponse;
import com.ptssam.backendapi.domain.projects.dto.ProjectSearchResponse;
import com.ptssam.backendapi.domain.projects.entity.ProjectStatus;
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

    @PostMapping("/project")
    // 제목과 발표일로 프로젝트를 만들고, 파일 업로드에 사용할 프로젝트 ID를 반환한다.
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

    @PostMapping("/project/{projectId}/complete")
    // 파일 업로드가 끝나면 문서 분석 작업을 등록하고 프로젝트 상태를 반환한다.
    public Mono<ResponseEntity<ApiResponse<ProjectResponse>>> completeUploads(
            @AuthenticationPrincipal Long userId,
            @PathVariable("projectId") long projectId) {
        return projectService.completeUploads(userId, projectId)
                .map(status -> ApiResponse.respond(
                        HttpStatus.OK,
                        "프로젝트 업로드를 완료했습니다.",
                        new ProjectResponse(Long.toString(projectId), status)));
    }

    @GetMapping("/projects")
    // 로그인한 사용자의 프로젝트 목록을 최신 생성 순으로 반환한다.
    public Mono<ResponseEntity<ApiResponse<List<ProjectSearchResponse>>>> list(
            @AuthenticationPrincipal Long userId) {
        return projectService.list(userId)
                .map(projects -> ApiResponse.respond(
                        HttpStatus.OK, "프로젝트 목록을 조회했습니다.", projects));
    }
}

