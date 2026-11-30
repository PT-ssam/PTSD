package com.ptssam.backendapi.domain.aistate.controller;

import com.ptssam.backendapi.domain.aistate.dto.AiStatePage;
import com.ptssam.backendapi.domain.aistate.dto.AiStatePutRequest;
import com.ptssam.backendapi.domain.aistate.dto.AiStateWriteResult;
import com.ptssam.backendapi.domain.aistate.entity.AiState;
import com.ptssam.backendapi.domain.aistate.service.AiStateService;
import com.ptssam.backendapi.global.response.ApiResponse;
import lombok.RequiredArgsConstructor;
import org.springframework.http.CacheControl;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;
import reactor.core.publisher.Mono;

// AI 서버가 작업 상태를 BE DB 에 저장·조회한다(AI 는 DB 에 직접 접근하지 않는다). 서비스 토큰 인증.
@RestController
@RequiredArgsConstructor
@RequestMapping("/internal/ai-states")
public class AiStateController {
    private final AiStateService service;

    @GetMapping("/{namespace}/{key}")
    public Mono<ResponseEntity<ApiResponse<AiState>>> get(@PathVariable("namespace") String namespace,
                                                          @PathVariable("key") String key) {
        return service.get(namespace, key).map(state -> ResponseEntity.ok().cacheControl(CacheControl.noStore())
                .body(ApiResponse.of(HttpStatus.OK, "AI 상태를 조회했습니다.", state)));
    }

    @GetMapping("/{namespace}")
    public Mono<ResponseEntity<ApiResponse<AiStatePage>>> list(@PathVariable("namespace") String namespace,
                                                               @RequestParam(name = "prefix", required = false) String prefix,
                                                               @RequestParam(name = "tag", required = false) String tag,
                                                               @RequestParam(name = "after", required = false) String after,
                                                               @RequestParam(name = "limit", required = false) Integer limit) {
        return service.list(namespace, prefix, tag, after, limit).map(page -> ResponseEntity.ok()
                .cacheControl(CacheControl.noStore()).body(ApiResponse.of(HttpStatus.OK, "AI 상태 목록을 조회했습니다.", page)));
    }

    @PutMapping("/{namespace}/{key}")
    public Mono<ResponseEntity<ApiResponse<AiStateWriteResult>>> put(@PathVariable("namespace") String namespace,
                                                                     @PathVariable("key") String key,
                                                                     @RequestBody AiStatePutRequest request) {
        return service.put(namespace, key, request)
                .map(result -> ApiResponse.respond(HttpStatus.OK, "AI 상태를 저장했습니다.", result));
    }

    @DeleteMapping("/{namespace}/{key}")
    public Mono<ResponseEntity<Void>> delete(@PathVariable("namespace") String namespace,
                                             @PathVariable("key") String key) {
        return service.delete(namespace, key).thenReturn(ResponseEntity.noContent().build());
    }
}
