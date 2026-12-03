package com.ptssam.backendapi.domain.personas.controller;

import com.ptssam.backendapi.domain.personas.dto.Preset;
import com.ptssam.backendapi.domain.personas.service.PresetService;

import com.ptssam.backendapi.global.response.ApiResponse;
import lombok.RequiredArgsConstructor;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.web.bind.annotation.*;
import reactor.core.publisher.Mono;

import java.util.List;

@RestController
@RequestMapping("/persona-presets")
@RequiredArgsConstructor
public class PresetController {
    private final PresetService service;

    // 현재 명단을 비공개 구성으로 저장한다.
    @PostMapping
    public Mono<ResponseEntity<ApiResponse<Preset.Summary>>> create(@AuthenticationPrincipal Long user,
                                                                    @RequestBody Preset.Create request) {
        return service.create(user, request)
                .map(result -> ApiResponse.respond(HttpStatus.CREATED, "구성을 저장했습니다.", result));
    }

    // 내 보관함 또는 공유 목록의 요약만 반환한다.
    @GetMapping
    public Mono<ResponseEntity<ApiResponse<List<Preset.Summary>>>> list(@AuthenticationPrincipal Long user,
                                                                        @RequestParam String scope) {
        return service.list(user, scope).collectList()
                .map(result -> ApiResponse.respond(HttpStatus.OK, "구성 목록을 조회했습니다.", result));
    }

    // 상세 조회는 대상 프로젝트나 질문을 생성하지 않는다.
    @GetMapping("/{id}")
    public Mono<ResponseEntity<ApiResponse<Preset.Detail>>> detail(@AuthenticationPrincipal Long user,
                                                                  @PathVariable long id) {
        return service.detail(user, id)
                .map(result -> ApiResponse.respond(HttpStatus.OK, "구성을 조회했습니다.", result));
    }

    // 소유자가 자신의 구성을 공개한다.
    @PutMapping("/{id}/sharing")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    public Mono<Void> share(@AuthenticationPrincipal Long user, @PathVariable long id) {
        return service.share(user, id);
    }

    // 보관함에서 숨긴 뒤에도 소유자는 공유를 해제할 수 있다.
    @DeleteMapping("/{id}/sharing")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    public Mono<Void> unshare(@AuthenticationPrincipal Long user, @PathVariable long id) {
        return service.unshare(user, id);
    }

    // 내 보관함에서만 숨기고 공유 상태는 유지한다.
    @DeleteMapping("/{id}")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    public Mono<Void> hide(@AuthenticationPrincipal Long user, @PathVariable long id) {
        return service.hide(user, id);
    }
}
