package com.ptssam.backendapi.domain.projects.controller;

import com.ptssam.backendapi.domain.projects.dto.ProjectFileResponse;
import com.ptssam.backendapi.domain.projects.entity.ProjectFileType;
import com.ptssam.backendapi.domain.projects.service.ProjectFileService;
import com.ptssam.backendapi.global.response.ApiResponse;
import lombok.RequiredArgsConstructor;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.http.codec.multipart.FilePart;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.stereotype.Controller;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestPart;
import org.springframework.web.bind.annotation.RestController;
import reactor.core.publisher.Mono;

@RestController
@RequiredArgsConstructor
@ConditionalOnProperty(prefix = "aws.s3", name = "enabled", havingValue = "true")
public class ProjectFileController {

    private final ProjectFileService projectFileService;

    @PutMapping(
            path = "/project/{projectId}/files/{fileType}",
            consumes = MediaType.MULTIPART_FORM_DATA_VALUE)
    public Mono<ResponseEntity<ApiResponse<ProjectFileResponse>>> upload(
            @AuthenticationPrincipal Long userId,
            @PathVariable("projectId") long projectId,
            @PathVariable("fileType") ProjectFileType fileType,
            @RequestPart("file") FilePart file) {
        return projectFileService.upload(userId, projectId, fileType, file)
                .map(result -> ApiResponse.respond(
                        result.created() ? HttpStatus.CREATED : HttpStatus.OK,
                        "프로젝트 파일을 저장했습니다.",
                        result.file()));
    }
}
