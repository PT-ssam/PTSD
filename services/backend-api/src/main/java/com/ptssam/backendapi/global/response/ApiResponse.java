package com.ptssam.backendapi.global.response;

import org.springframework.http.HttpStatusCode;
import org.springframework.http.ResponseEntity;

import java.time.Instant;

public record ApiResponse<T>(String timestamp, int status, String message, T data) {

    public static <T> ApiResponse<T> of(HttpStatusCode status, String message, T data) {
        return new ApiResponse<>(Instant.now().toString(), status.value(), message, data);
    }

    public static <T> ResponseEntity<ApiResponse<T>> respond(
            HttpStatusCode status, String message, T data
    ) {
        return ResponseEntity.status(status).body(of(status, message, data));
    }
}
