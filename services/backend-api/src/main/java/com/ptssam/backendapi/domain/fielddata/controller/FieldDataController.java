package com.ptssam.backendapi.domain.fielddata.controller;

import com.ptssam.backendapi.domain.fielddata.dto.FieldDataModels.CreateRequest;
import com.ptssam.backendapi.domain.fielddata.dto.FieldDataModels.Detail;
import com.ptssam.backendapi.domain.fielddata.dto.FieldDataModels.Summary;
import com.ptssam.backendapi.domain.fielddata.dto.FieldDataModels.QaInput;
import com.ptssam.backendapi.domain.fielddata.dto.FieldDataModels.QaUpdateRequest;
import com.ptssam.backendapi.domain.fielddata.dto.FieldDataModels.TrashItem;
import com.ptssam.backendapi.domain.fielddata.dto.FieldDataModels.UpdateRequest;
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
import org.springframework.web.bind.annotation.PatchMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;
import reactor.core.publisher.Mono;

import java.time.OffsetDateTime;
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

    // 내 휴지통 자료를 삭제 시각 최신순으로 조회한다.
    @GetMapping("/trash")
    public Mono<ResponseEntity<ApiResponse<List<TrashItem>>>> trash(
            @AuthenticationPrincipal Long userId, @RequestParam(defaultValue = "0") int page,
            @RequestParam(defaultValue = "50") int size,
            @RequestParam(required = false) OffsetDateTime beforeDeletedAt,
            @RequestParam(required = false) Long beforeId) {
        return service.trash(userId, page, size, beforeDeletedAt, beforeId)
                .map(data -> ApiResponse.respond(HttpStatus.OK, "삭제한 현장데이터를 조회했습니다.", data));
    }

    // 삭제한 내 자료를 일반 목록과 검색에 다시 포함한다.
    @PostMapping("/{id}/restore")
    public Mono<ResponseEntity<Void>> restore(@AuthenticationPrincipal Long userId, @PathVariable @Positive long id) {
        return service.restore(userId, id).thenReturn(ResponseEntity.noContent().build());
    }

    // 이름과 제안 결과 중 요청에 들어온 값만 바꾼다.
    @PatchMapping("/{id}")
    public Mono<ResponseEntity<ApiResponse<Detail>>> update(@AuthenticationPrincipal Long userId,
            @PathVariable @Positive long id, @Valid @RequestBody UpdateRequest request) {
        return service.update(userId, id, request)
                .map(data -> ApiResponse.respond(HttpStatus.OK, "현장데이터를 수정했습니다.", data));
    }

    // 기존 자료에 검색 가능한 질문 한 건을 추가한다.
    @PostMapping("/{id}/qa")
    public Mono<ResponseEntity<ApiResponse<Detail>>> addQuestion(@AuthenticationPrincipal Long userId,
            @PathVariable @Positive long id, @Valid @RequestBody QaInput request) {
        return service.addQuestion(userId, id, request)
                .map(data -> ApiResponse.respond(HttpStatus.CREATED, "현장 질문을 등록했습니다.", data));
    }

    // 질문과 답변을 수정한 뒤 현재 자료를 반환한다.
    @PatchMapping("/{id}/qa/{fieldQuestionId}")
    public Mono<ResponseEntity<ApiResponse<Detail>>> updateQuestion(@AuthenticationPrincipal Long userId,
            @PathVariable @Positive long id, @PathVariable @Positive long fieldQuestionId,
            @Valid @RequestBody QaUpdateRequest request) {
        return service.updateQuestion(userId, id, fieldQuestionId, request)
                .map(data -> ApiResponse.respond(HttpStatus.OK, "현장 질문을 수정했습니다.", data));
    }

    // 앞으로 현장 질문 검색에서 이 질문을 제외한다.
    @DeleteMapping("/{id}/qa/{fieldQuestionId}")
    public Mono<ResponseEntity<Void>> deleteQuestion(@AuthenticationPrincipal Long userId,
            @PathVariable @Positive long id, @PathVariable @Positive long fieldQuestionId) {
        return service.deleteQuestion(userId, id, fieldQuestionId).thenReturn(ResponseEntity.noContent().build());
    }

    // 이후 검색·선택에서 자료를 제외한다.
    @DeleteMapping("/{id}")
    public Mono<ResponseEntity<Void>> delete(@AuthenticationPrincipal Long userId, @PathVariable @Positive long id) {
        return service.delete(userId, id).thenReturn(ResponseEntity.noContent().build());
    }
}
