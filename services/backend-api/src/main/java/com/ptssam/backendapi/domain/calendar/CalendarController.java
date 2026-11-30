package com.ptssam.backendapi.domain.calendar;

import com.ptssam.backendapi.global.response.ApiResponse;
import lombok.RequiredArgsConstructor;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import reactor.core.publisher.Mono;

import java.util.List;
import java.util.Map;

/**
 * 일정 화면(FE calendarApi.js)이 쓰는 월 단위 일정 조회.
 * FE 계약: {@code GET /api/calendar?from=2026-09&to=2027-01} → 월(YYYY-MM)별 일정 목록.
 * 지금은 내 프로젝트의 발표 예정일만 돌려준다. 사용자가 만든 일정(store.events)은 아직 FE 브라우저에만 있다.
 */
@RestController
@RequiredArgsConstructor
public class CalendarController {

    private final CalendarService calendarService;

    @GetMapping("/calendar")
    public Mono<ResponseEntity<ApiResponse<Map<String, List<CalendarItem>>>>> months(
            @AuthenticationPrincipal Long userId,
            @RequestParam("from") String from,
            @RequestParam("to") String to) {
        return Mono.defer(() -> calendarService.months(userId, from, to))
                .map(months -> ApiResponse.respond(HttpStatus.OK, "일정을 조회했습니다.", months));
    }
}
