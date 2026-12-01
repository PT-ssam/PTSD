package com.ptssam.backendapi.domain.personas.controller;

import com.ptssam.backendapi.domain.personas.dto.PersonaOptionsResponse;
import com.ptssam.backendapi.domain.personas.dto.PersonaQuestionReadinessRequest;
import com.ptssam.backendapi.domain.personas.dto.PersonaSetStatusResponse;
import com.ptssam.backendapi.domain.personas.dto.PersonaDraft;
import com.ptssam.backendapi.domain.personas.dto.ChangePersonaAvatarRequest;
import com.ptssam.backendapi.domain.personas.dto.PersonaSetIdResponse;
import com.ptssam.backendapi.domain.personas.dto.PersonaSetResponse;
import com.ptssam.backendapi.domain.personas.dto.ProjectPersonaSpecialtyResponse;
import com.ptssam.backendapi.domain.personas.dto.SavePersonaSetRequest;
import com.ptssam.backendapi.domain.personas.dto.SessionPersonaSetResponse;
import com.ptssam.backendapi.domain.personas.service.PersonaQueryService;
import com.ptssam.backendapi.domain.personas.service.PersonaService;
import com.ptssam.backendapi.global.response.ApiResponse;
import lombok.RequiredArgsConstructor;
import org.springframework.http.CacheControl;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.server.ServerWebExchange;
import reactor.core.publisher.Mono;
import tools.jackson.databind.ObjectMapper;

import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.HexFormat;
import java.util.List;

@RestController
@RequiredArgsConstructor
public class PersonaController {

    private final PersonaQueryService personaQueryService;
    private final PersonaService personaService;
    private final ObjectMapper objectMapper;

    // 공통 선택지 내용이 같으면 브라우저가 기존 응답을 재사용한다.
    @GetMapping("/persona-options")
    public Mono<ResponseEntity<ApiResponse<PersonaOptionsResponse>>> listOptions(ServerWebExchange exchange) {
        return personaQueryService.listOptions().flatMap(options -> {
            var headers = exchange.getResponse().getHeaders();
            headers.setCacheControl(CacheControl.noCache().cachePrivate());
            String etag = optionsEtag(options);
            if (exchange.checkNotModified(etag)) {
                return Mono.empty();
            }
            return Mono.just(ResponseEntity.ok().eTag(etag)
                    .body(ApiResponse.of(HttpStatus.OK, "페르소나 선택지를 조회했습니다.", options)));
        });
    }

    // 선택지 데이터만 해시해서 응답 시각이나 파드 재시작에 영향을 받지 않게 한다.
    private String optionsEtag(PersonaOptionsResponse options) {
        try {
            byte[] hash = MessageDigest.getInstance("SHA-256").digest(objectMapper.writeValueAsBytes(options));
            return "W/\"" + HexFormat.of().formatHex(hash) + "\"";
        } catch (NoSuchAlgorithmException exception) {
            throw new IllegalStateException("SHA-256을 사용할 수 없습니다.", exception);
        }
    }

    // 설정 창에서 선택 가능한 프로젝트별 세부 분야를 조회한다.
    @GetMapping("/project/{projectId}/persona-specialties")
    public Mono<ResponseEntity<ApiResponse<List<ProjectPersonaSpecialtyResponse>>>> listSpecialties(
            @AuthenticationPrincipal Long userId, @PathVariable("projectId") long projectId) {
        return personaQueryService.listSpecialties(projectId, userId)
                .map(specialties -> ApiResponse.respond(HttpStatus.OK, "프로젝트 세부 분야를 조회했습니다.", specialties));
    }

    // 설정 창에서 확정한 최종 명단을 요청 순서대로 새 구성에 저장한다.
    @PostMapping("/project/{projectId}/persona-sets")
    public Mono<ResponseEntity<ApiResponse<PersonaSetIdResponse>>> saveSet(
            @AuthenticationPrincipal Long userId, @PathVariable("projectId") long projectId,
            @RequestBody SavePersonaSetRequest request) {
        return personaService.saveSet(projectId, userId, request).map(this::revisionResponse);
    }

    // 이전 회차의 위원을 직접 수정하지 않고, 선택한 한 명만 교체한 구성 ID를 반환한다.
    @PostMapping("/project/{projectId}/persona-sets/{setId}/members/{personaId}/revisions")
    public Mono<ResponseEntity<ApiResponse<PersonaSetIdResponse>>> reviseMember(
            @AuthenticationPrincipal Long userId, @PathVariable("projectId") long projectId,
            @PathVariable("setId") long setId, @PathVariable("personaId") long personaId,
            @RequestBody PersonaDraft draft) {
        return personaService.reviseMember(projectId, userId, setId, personaId, draft)
                .map(this::revisionResponse);
    }

    // 기준 구성은 보존하고, 새 위원을 마지막에 추가한 구성 ID를 반환한다.
    @PostMapping("/project/{projectId}/persona-sets/{setId}/members")
    public Mono<ResponseEntity<ApiResponse<PersonaSetIdResponse>>> addMember(
            @AuthenticationPrincipal Long userId, @PathVariable("projectId") long projectId,
            @PathVariable("setId") long setId, @RequestBody PersonaDraft draft) {
        return personaService.addMember(projectId, userId, setId, draft)
                .map(this::revisionResponse);
    }

    // 아바타 변경으로 생성한 구성은 201, 같은 아바타 선택이나 재전송은 200으로 구성 ID를 반환한다.
    @PostMapping("/project/{projectId}/persona-sets/{setId}/members/{personaId}/avatar")
    public Mono<ResponseEntity<ApiResponse<PersonaSetIdResponse>>> changeAvatar(
            @AuthenticationPrincipal Long userId, @PathVariable("projectId") long projectId,
            @PathVariable("setId") long setId, @PathVariable("personaId") long personaId,
            @RequestBody ChangePersonaAvatarRequest request) {
        return personaService.changeAvatar(projectId, userId, setId, personaId, request.avatarId())
                .map(this::revisionResponse);
    }

    private ResponseEntity<ApiResponse<PersonaSetIdResponse>> revisionResponse(PersonaService.Revision revision) {
        return ApiResponse.respond(revision.created() ? HttpStatus.CREATED : HttpStatus.OK,
                revision.created() ? "심사위원 구성을 새로 저장했습니다." : "기존 심사위원 구성을 사용합니다.",
                new PersonaSetIdResponse(Long.toString(revision.setId())));
    }

    // 이 위원과 자료로 만든 준비 질문을 재사용할 수 있는지 확인한다.
    @PostMapping("/project/{projectId}/persona-sets/question-readiness")
    public Mono<ResponseEntity<ApiResponse<QuestionReadinessResponse>>> questionReadiness(
            @AuthenticationPrincipal Long userId, @PathVariable("projectId") long projectId,
            @RequestBody PersonaQuestionReadinessRequest request) {
        return personaService.questionReadiness(projectId, userId, request.draft(), request.fieldDataId())
                .map(ready -> ApiResponse.respond(HttpStatus.OK, "위원의 질문 준비 여부를 조회했습니다.",
                        new QuestionReadinessResponse(ready)));
    }

    public record QuestionReadinessResponse(boolean ready) {}

    // 저장한 구성의 위원 ID와 현장데이터 연결을 조회한다.
    @GetMapping("/project/{projectId}/persona-sets/{personaSetId}")
    public Mono<ResponseEntity<ApiResponse<PersonaSetResponse>>> getSet(
            @AuthenticationPrincipal Long userId, @PathVariable("projectId") long projectId,
            @PathVariable("personaSetId") long personaSetId) {
        return personaQueryService.getSet(projectId, userId, personaSetId)
                .map(set -> ApiResponse.respond(HttpStatus.OK, "심사위원 구성을 조회했습니다.", set));
    }

    // FE가 수정 저장 후 받은 구성 ID로 질문 생성 상태를 조회한다.
    @GetMapping("/project/{projectId}/persona-sets/{personaSetId}/status")
    public Mono<ResponseEntity<ApiResponse<PersonaSetStatusResponse>>> getSetStatus(
            @AuthenticationPrincipal Long userId, @PathVariable("projectId") long projectId,
            @PathVariable("personaSetId") long personaSetId) {
        return personaQueryService.getSetStatus(projectId, userId, personaSetId)
                .map(status -> ApiResponse.respond(HttpStatus.OK, "심사위원 구성의 준비 상태를 조회했습니다.", status));
    }

    // 심사위원 설정 화면에 내 프로젝트의 최초 구성 5명을 표시 순서대로 반환한다.
    @GetMapping("/project/{projectId}/personas/initial")
    public Mono<ResponseEntity<ApiResponse<PersonaSetResponse>>> getInitial(
            @AuthenticationPrincipal Long userId, @PathVariable("projectId") long projectId) {
        return personaQueryService.getInitial(projectId, userId)
                .map(set -> ApiResponse.respond(HttpStatus.OK, "최초 심사위원 구성을 조회했습니다.", set));
    }

    // 가장 최근에 실제로 시작한 회차에서 사용한 구성과 참여자를 불러온다.
    @GetMapping("/project/{projectId}/sessions/latest/personas")
    public Mono<ResponseEntity<ApiResponse<SessionPersonaSetResponse>>> getLatest(
            @AuthenticationPrincipal Long userId, @PathVariable("projectId") long projectId) {
        return getSessionSet(projectId, userId, null);
    }

    // 선택한 회차에 저장된 구성을 그대로 반환한다. 시작 전 회차도 조회할 수 있다.
    @GetMapping("/project/{projectId}/sessions/{sessionId}/personas")
    public Mono<ResponseEntity<ApiResponse<SessionPersonaSetResponse>>> getSession(
            @AuthenticationPrincipal Long userId, @PathVariable("projectId") long projectId, @PathVariable("sessionId") long sessionId) {
        return getSessionSet(projectId, userId, sessionId);
    }

    private Mono<ResponseEntity<ApiResponse<SessionPersonaSetResponse>>> getSessionSet(
            long projectId, long userId, Long sessionId) {
        return personaQueryService.getSessionSet(projectId, userId, sessionId)
                .map(set -> ApiResponse.respond(HttpStatus.OK, "회차 심사위원 구성을 조회했습니다.", set));
    }
}
