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
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.util.MultiValueMap;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RequestPart;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.reactive.HandlerMapping;
import org.springframework.web.server.ResponseStatusException;
import org.springframework.web.server.ServerWebExchange;
import org.springframework.web.server.ServerWebInputException;
import reactor.core.publisher.Mono;

import java.util.Map;

@RestController
@RequiredArgsConstructor
@ConditionalOnProperty(prefix = "aws.s3", name = "enabled", havingValue = "true")
public class ProjectFileController {

    private final ProjectFileService projectFileService;

    // 요청마다 문서 한 개를 올린다. RFP·제안서·추가자료는 서로 다른 파일을 추가하고, 같은 내용·형식의 재전송은 기존 파일을 반환한다.
    // 자료 등록 상태의 현재 회차에서만 파일을 받는다. 회차를 생략한 기존 요청은 최초 등록으로 처리한다.
    @PutMapping(
            path = "/project/{projectId}/files/{fileType}",
            consumes = MediaType.MULTIPART_FORM_DATA_VALUE)
    public Mono<ResponseEntity<ApiResponse<ProjectFileResponse>>> upload(
            @AuthenticationPrincipal Long userId,
            @PathVariable("projectId") long projectId,
            @PathVariable("fileType") ProjectFileType fileType,
            @RequestPart("file") FilePart file,
            @RequestParam MultiValueMap<String, String> query) {
        Long requestedAttempt = positiveQueryValue(query, "analysisAttempt");
        long analysisAttempt = requestedAttempt == null ? 1 : requestedAttempt;
        return projectFileService.upload(userId, projectId, fileType, file,
                        positiveQueryValue(query, "retryFileId"), analysisAttempt)
                .map(result -> ApiResponse.respond(
                        result.created() ? HttpStatus.CREATED : HttpStatus.OK,
                        "프로젝트 파일을 저장했습니다.",
                        result.file()));
    }

    private static Long positiveQueryValue(MultiValueMap<String, String> query, String name) {
        var values = query.get(name);
        if (values == null) return null;
        String value = values.size() == 1 ? values.getFirst() : null;
        if (value != null && value.matches("[0-9]+")) {
            try {
                long id = Long.parseLong(value);
                if (id > 0) return id;
            } catch (NumberFormatException ignored) {
                // PostgreSQL bigint 범위를 벗어난 값도 잘못된 요청이다.
            }
        }
        throw new ResponseStatusException(HttpStatus.BAD_REQUEST, name + "에는 양의 정수 하나를 지정해 주세요.");
    }

    // 등록 화면에서 선택한 파일 한 개를 취소한다. 완료된 프로젝트의 자료는 고정된다.
    @DeleteMapping("/project/{projectId}/files/{fileId}")
    public Mono<ResponseEntity<ApiResponse<Void>>> delete(
            @AuthenticationPrincipal Long userId,
            @PathVariable("projectId") long projectId,
            @PathVariable("fileId") long fileId) {
        return projectFileService.delete(userId, projectId, fileId)
                .thenReturn(ApiResponse.respond(HttpStatus.OK, "파일 등록을 취소했습니다.", null));
    }

    // 업로드 오류에 문서 종류를 담아 프론트에서 실패한 파일을 표시할 수 있게 한다.
    @ExceptionHandler(ResponseStatusException.class)
    public ResponseEntity<ApiResponse<Map<String, ProjectFileType>>> uploadError(
            ResponseStatusException error, ServerWebExchange exchange) {
        String message = error instanceof ServerWebInputException
                ? "요청 본문이 올바르지 않습니다." : error.getReason();
        if (message == null || message.isBlank()) {
            message = "요청을 처리할 수 없습니다.";
        }

        // 파일 파트가 없어도 URL에 유효한 문서 종류가 있으면 같은 항목에 오류를 표시할 수 있다.
        Map<String, String> path = exchange.getAttributeOrDefault(
                HandlerMapping.URI_TEMPLATE_VARIABLES_ATTRIBUTE, Map.of());
        String requestedType = path.get("fileType");
        for (var type : ProjectFileType.values()) {
            if (type.name().equals(requestedType)) {
                return ApiResponse.respond(error.getStatusCode(), message, Map.of("fileType", type));
            }
        }
        return ApiResponse.respond(error.getStatusCode(), message, null);
    }
}
