package com.ptssam.backendapi.domain.notifications;

import com.ptssam.backendapi.global.response.ApiResponse;
import lombok.RequiredArgsConstructor;
import org.springframework.http.HttpStatus;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.web.bind.annotation.*;
import reactor.core.publisher.Mono;

@RestController
@RequiredArgsConstructor
@RequestMapping("/notifications")
class NotificationController {
    private final NotificationService service;

    @GetMapping
    Mono<ApiResponse<NotificationService.Page>> list(@AuthenticationPrincipal Long userId,
            @RequestParam(defaultValue = "false") boolean unread, @RequestParam(required = false) Long cursor,
            @RequestParam(defaultValue = "50") int limit) {
        return service.list(userId, unread, cursor, limit)
                .map(page -> ApiResponse.of(HttpStatus.OK, "알림을 조회했습니다.", page));
    }

    @PatchMapping("/{id}/read")
    Mono<ApiResponse<Void>> read(@AuthenticationPrincipal Long userId, @PathVariable long id) {
        return service.read(userId, id).thenReturn(ApiResponse.of(HttpStatus.OK, "알림을 읽었습니다.", null));
    }

    @PostMapping("/read-all")
    Mono<ApiResponse<Void>> readAll(@AuthenticationPrincipal Long userId) {
        return service.readAll(userId).thenReturn(ApiResponse.of(HttpStatus.OK, "모든 알림을 읽었습니다.", null));
    }
}
