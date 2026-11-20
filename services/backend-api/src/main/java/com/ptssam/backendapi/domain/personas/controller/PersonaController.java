package com.ptssam.backendapi.domain.personas.controller;

import com.ptssam.backendapi.domain.personas.dto.PersonaSetResponse;
import com.ptssam.backendapi.domain.personas.service.PersonaQueryService;
import com.ptssam.backendapi.global.response.ApiResponse;
import lombok.RequiredArgsConstructor;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RestController;
import reactor.core.publisher.Mono;

@RestController
@RequiredArgsConstructor
public class PersonaController {

    private final PersonaQueryService personaQueryService;

    // 심사위원 설정 화면에 내 프로젝트의 최초 구성 5명을 표시 순서대로 반환한다.
    @GetMapping("/project/{projectId}/personas/initial")
    public Mono<ResponseEntity<ApiResponse<PersonaSetResponse>>> getInitial(
            @AuthenticationPrincipal Long userId, @PathVariable("projectId") long projectId) {
        return personaQueryService.getInitial(projectId, userId)
                .map(set -> ApiResponse.respond(HttpStatus.OK, "최초 심사위원 구성을 조회했습니다.", set));
    }
}
