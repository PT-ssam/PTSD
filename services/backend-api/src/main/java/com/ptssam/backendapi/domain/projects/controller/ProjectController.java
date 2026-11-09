package com.ptssam.backendapi.domain.projects.controller;


import com.ptssam.backendapi.domain.projects.dto.CreateProjectRequest;
import com.ptssam.backendapi.domain.projects.dto.ProjectResponse;
import com.ptssam.backendapi.domain.projects.entity.ProjectStatus;
import com.ptssam.backendapi.domain.projects.service.ProjectService;
import com.ptssam.backendapi.global.response.ApiResponse;
import jakarta.validation.Valid;
import lombok.RequiredArgsConstructor;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.stereotype.Controller;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RestController;
import reactor.core.publisher.Mono;

@RestController
@RequiredArgsConstructor
public class ProjectController {

    private final ProjectService projectService;

    @PostMapping("/project")
    public Mono<ResponseEntity<ApiResponse<ProjectResponse>>> create(
            @AuthenticationPrincipal Long userId,
            @Valid @RequestBody CreateProjectRequest request
            ){
        return projectService.create(userId, request.title())
                .map(id -> ApiResponse.respond(
                        HttpStatus.CREATED,
                        "프로젝트를 생성했습니다",
                        new ProjectResponse(id.toString(), ProjectStatus.UPLOADING)
                ));
    }

}

