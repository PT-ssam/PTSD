package com.ptssam.backendapi.domain.internal.controller;

import com.ptssam.backendapi.domain.projects.dto.DocumentJobResult;
import com.ptssam.backendapi.domain.projects.dto.FileChunkSearchRequest;
import com.ptssam.backendapi.domain.projects.dto.FileChunkSearchResponse;
import com.ptssam.backendapi.domain.projects.service.DocumentJobService;
import com.ptssam.backendapi.domain.projects.service.FileChunkSearchService;
import com.ptssam.backendapi.domain.personas.dto.PersonaGenerationResult;
import com.ptssam.backendapi.domain.personas.dto.PersonaSetIdResponse;
import com.ptssam.backendapi.domain.personas.dto.RegisterInitialPersonaSetRequest;
import com.ptssam.backendapi.domain.sessions.service.SessionService;
import com.ptssam.backendapi.domain.sessions.service.EvaluationJobResultService;
import com.ptssam.backendapi.global.response.ApiResponse;
import org.springframework.http.CacheControl;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import com.ptssam.backendapi.domain.personas.service.PersonaResultService;
import lombok.RequiredArgsConstructor;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;
import reactor.core.publisher.Mono;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.ObjectMapper;

import java.util.UUID;

@RestController
@RequiredArgsConstructor
@RequestMapping("/internal")
public class InternalController {

    private final DocumentJobService documentJobService;
    private final FileChunkSearchService fileChunkSearch;

    private final PersonaResultService personaResults;
    private final SessionService sessionService;
    private final EvaluationJobResultService evaluationResults;
    private final ObjectMapper objectMapper;

    // AI가 질문과 답변의 근거를 찾을 때 프로젝트 자료에 한정해 검색한다.
    @PostMapping("/project/{projectId}/chunks/search")
    public Mono<ResponseEntity<ApiResponse<FileChunkSearchResponse>>> searchChunks(
            @PathVariable("projectId") long projectId, @RequestBody FileChunkSearchRequest request) {
        return fileChunkSearch.search(projectId, request)
                .map(result -> ResponseEntity.ok().cacheControl(CacheControl.noStore())
                        .body(ApiResponse.of(HttpStatus.OK, "문서 청크를 검색했습니다.", result)));
    }

    // AI가 WebSocket에서 받은 회차 ID로 시작 질문 후보를 가져간다.
    @GetMapping("/sessions/{sessionId}/questions")
    public Mono<ResponseEntity<ApiResponse<JsonNode>>> sessionQuestions(@PathVariable("sessionId") long sessionId) {
        return sessionService.findStartQuestions(sessionId)
                .map(objectMapper::readTree)
                .map(questions -> ResponseEntity.ok().cacheControl(CacheControl.noStore())
                        .body(ApiResponse.of(HttpStatus.OK, "세션 질문을 조회했습니다.", questions)));
    }

    // AI가 회차 시작·재개 때 참여 위원에게 직접 지정된 현장 Q&A를 가져간다.
    @GetMapping("/sessions/{sessionId}/field-data")
    public Mono<ResponseEntity<ApiResponse<JsonNode>>> sessionFieldData(@PathVariable("sessionId") long sessionId) {
        return sessionService.findFieldData(sessionId)
                .map(objectMapper::readTree)
                .map(data -> ResponseEntity.ok().cacheControl(CacheControl.noStore())
                        .body(ApiResponse.of(HttpStatus.OK, "회차 현장데이터를 조회했습니다.", data)));
    }

    // 회차 중 AI가 생성한 동적 꼬리질문·끼어들기 질문을 questions 테이블에 저장한다.
    @PostMapping("/sessions/{sessionId}/questions")
    public Mono<ResponseEntity<ApiResponse<SessionQuestionIdResponse>>> addSessionQuestion(
            @PathVariable("sessionId") long sessionId, @RequestBody AddSessionQuestionRequest request) {
        return sessionService.addSessionQuestion(
                        sessionId, request.personaId(), request.text(), request.priority(), request.metadata())
                .map(id -> ApiResponse.respond(HttpStatus.OK, "세션 질문을 저장했습니다.",
                        new SessionQuestionIdResponse(Long.toString(id))));
    }

    public record AddSessionQuestionRequest(long personaId, String text, Integer priority, JsonNode metadata) {}
    public record SessionQuestionIdResponse(String questionId) {}

    // AI가 정한 최초 5명을 등록한다. 같은 초안을 다시 보내면 기존 구성 ID를 반환한다.
    @PostMapping("/project/{projectId}/personas/initial")
    public Mono<ResponseEntity<ApiResponse<PersonaSetIdResponse>>> registerInitial(
            @PathVariable("projectId") long projectId, @RequestBody RegisterInitialPersonaSetRequest request) {
        return documentJobService.registerDrafts(projectId, request.personas(), request.technologySpecialties(), request.jobId())
                .map(id -> ApiResponse.respond(HttpStatus.OK, "최초 심사위원 구성을 등록했습니다.",
                        new PersonaSetIdResponse(id.toString())));
    }

    // 같은 시도의 결과를 재전송해도 최초 구성을 한 번만 공개한다.
    @PostMapping("/persona-generation-jobs/{jobId}/result")
    public Mono<ResponseEntity<Void>> personaResult(@PathVariable("jobId") UUID jobId,
                                                   @RequestBody PersonaGenerationResult request) {
        return personaResults.apply(jobId, request).thenReturn(ResponseEntity.noContent().build());
    }

    // 파일 한 건의 파싱 결과를 반영한다. 같은 결과의 재전송도 204로 응답한다.
    @PostMapping("/file-parsing-jobs/{jobId}/result")
    public Mono<ResponseEntity<Void>> fileParsingResult(@PathVariable("jobId") UUID jobId,
                                                        @RequestBody DocumentJobResult request) {
        return documentJobService.applyFileResult(jobId, request).thenReturn(ResponseEntity.noContent().build());
    }

    // 파일 임베딩 결과를 반영한다. 이미 처리한 동일 결과도 204로 응답한다.
    @PostMapping("/file-embedding-jobs/{jobId}/result")
    public Mono<ResponseEntity<Void>> fileEmbeddingResult(@PathVariable("jobId") UUID jobId,
                                                         @RequestBody DocumentJobResult request) {
        return documentJobService.applyFileEmbeddingResult(jobId, request)
                .thenReturn(ResponseEntity.noContent().build());
    }

    // 워커가 확정한 분석 결과를 작업 ID로 받아 반영한다.
    @PostMapping("/document-jobs/{jobId}/result")
    public Mono<ResponseEntity<Void>> result(@PathVariable("jobId") UUID jobId,
                                             @RequestBody DocumentJobResult request) {
        return documentJobService.applyResult(jobId, request).thenReturn(ResponseEntity.noContent().build());
    }

    // AI 워커가 완료한 평가를 저장한다. 같은 시도의 동일 결과를 다시 보내도 204를 반환한다.
    @PostMapping(path = "/evaluation-jobs/{jobId}/result", consumes = MediaType.APPLICATION_JSON_VALUE)
    public Mono<ResponseEntity<Void>> evaluationResult(@PathVariable("jobId") UUID jobId, @RequestBody byte[] request) {
        return evaluationResults.apply(jobId, request).thenReturn(ResponseEntity.noContent().build());
    }
}
