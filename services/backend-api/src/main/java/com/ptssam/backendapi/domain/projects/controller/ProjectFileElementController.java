package com.ptssam.backendapi.domain.projects.controller;

import com.ptssam.backendapi.domain.projects.dto.ProjectFileElementContextResponse;
import com.ptssam.backendapi.domain.projects.service.ProjectFileElementService;
import com.ptssam.backendapi.global.response.ApiResponse;
import lombok.RequiredArgsConstructor;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import reactor.core.publisher.Mono;

@RestController
@RequiredArgsConstructor
@ConditionalOnProperty(prefix = "aws.s3", name = "enabled", havingValue = "true")
public class ProjectFileElementController {
    private final ProjectFileElementService elements;

    // 보고서의 파일·요소 ID로 파싱된 원문과 앞뒤 요소를 조회한다.
    @GetMapping("/project/{projectId}/files/{fileId}/elements/{elementId}")
    public Mono<ResponseEntity<ApiResponse<ProjectFileElementContextResponse>>> get(
            @AuthenticationPrincipal Long userId,
            @PathVariable long projectId,
            @PathVariable long fileId,
            @PathVariable String elementId,
            @RequestParam(required = false) Integer context) {
        return elements.get(userId, projectId, fileId, elementId, context == null ? 1 : context)
                .map(result -> ApiResponse.respond(HttpStatus.OK, "문서 원문을 조회했습니다.", result));
    }
}
