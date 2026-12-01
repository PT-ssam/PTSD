package com.ptssam.backendapi.domain.fielddata.controller;

import com.ptssam.backendapi.domain.fielddata.dto.FieldDataModels.CreateRequest;
import com.ptssam.backendapi.domain.fielddata.dto.FieldDataModels.Detail;
import com.ptssam.backendapi.domain.fielddata.dto.FieldDataModels.Summary;
import com.ptssam.backendapi.domain.fielddata.service.FieldDataService;
import com.ptssam.backendapi.global.response.ApiResponse;
import jakarta.validation.Valid;
import jakarta.validation.constraints.Positive;
import lombok.RequiredArgsConstructor;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;
import reactor.core.publisher.Mono;

import java.util.List;

@RestController
@RequestMapping("/field-data")
@RequiredArgsConstructor
public class FieldDataController {
    private final FieldDataService service;

    // 로그인 사용자 소유의 현장데이터를 목록으로 반환한다.
    @GetMapping
    public Mono<ResponseEntity<ApiResponse<List<Summary>>>> list(@AuthenticationPrincipal Long userId) {
        return service.list(userId).map(data -> ApiResponse.respond(HttpStatus.OK, "현장데이터 목록을 조회했습니다.", data));
    }

    // 자료 한 건과 안에 등록된 Q&A를 조회한다.
    @GetMapping("/{id}")
    public Mono<ResponseEntity<ApiResponse<Detail>>> find(@AuthenticationPrincipal Long userId, @PathVariable @Positive long id) {
        return service.find(userId, id).map(data -> ApiResponse.respond(HttpStatus.OK, "현장데이터를 조회했습니다.", data));
    }

    // 직접 작성한 Q&A와 검색용 임베딩을 등록한다.
    @PostMapping
    public Mono<ResponseEntity<ApiResponse<Detail>>> create(@AuthenticationPrincipal Long userId, @Valid @RequestBody CreateRequest request) {
        return service.create(userId, request)
                .map(data -> ApiResponse.respond(HttpStatus.CREATED, "현장데이터를 등록했습니다.", data));
    }

    // 이후 검색·선택에서 자료를 제외한다.
    @DeleteMapping("/{id}")
    public Mono<ResponseEntity<Void>> delete(@AuthenticationPrincipal Long userId, @PathVariable @Positive long id) {
        return service.delete(userId, id).thenReturn(ResponseEntity.noContent().build());
    }
}
