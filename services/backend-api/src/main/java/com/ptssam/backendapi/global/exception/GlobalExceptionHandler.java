package com.ptssam.backendapi.global.exception;

import com.ptssam.backendapi.domain.personas.exception.PersonaOptionInvalidException;
import com.ptssam.backendapi.global.response.ApiResponse;
import com.ptssam.backendapi.global.security.SecurityFailureLog;
import lombok.extern.slf4j.Slf4j;
import org.springframework.http.HttpStatus;
import org.springframework.http.HttpStatusCode;
import org.springframework.http.ResponseEntity;
import org.springframework.security.access.AccessDeniedException;
import org.springframework.security.core.AuthenticationException;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.RestControllerAdvice;
import org.springframework.web.bind.support.WebExchangeBindException;
import org.springframework.web.server.ResponseStatusException;
import org.springframework.web.server.ServerWebInputException;
import org.springframework.web.server.ServerWebExchange;
import reactor.core.publisher.Mono;

import java.util.Map;

@Slf4j
@RestControllerAdvice
public class GlobalExceptionHandler {

    // Security 예외는 Security 필터가 401/403으로 처리하도록 전달한다.
    @ExceptionHandler({AccessDeniedException.class, AuthenticationException.class})
    public Mono<Void> propagateSecurityException(Exception exception) {
        return Mono.error(exception);
    }

    @ExceptionHandler(WebExchangeBindException.class)
    public ResponseEntity<ApiResponse<Void>> handleValidation(WebExchangeBindException exception) {
        String message = exception.getFieldErrors().stream()
                .map(error -> error.getDefaultMessage())
                .filter(value -> value != null && !value.isBlank())
                .findFirst()
                .orElse("요청 값이 올바르지 않습니다.");
        return ApiResponse.respond(HttpStatus.BAD_REQUEST, message, null);
    }

    @ExceptionHandler(ServerWebInputException.class)
    public ResponseEntity<ApiResponse<Void>> handleInput(ServerWebInputException exception) {
        return ApiResponse.respond(HttpStatus.BAD_REQUEST, "요청 본문이 올바르지 않습니다.", null);
    }

    @ExceptionHandler(PersonaOptionInvalidException.class)
    public ResponseEntity<ApiResponse<Map<String, String>>> handlePersonaOption(PersonaOptionInvalidException exception) {
        return ApiResponse.respond(HttpStatus.BAD_REQUEST, exception.getMessage(),
                Map.of("errorCode", "PERSONA_OPTION_INVALID"));
    }

    @ExceptionHandler(ResponseStatusException.class)
    public ResponseEntity<ApiResponse<Void>> handleStatus(ResponseStatusException exception,
                                                         ServerWebExchange exchange) {
        HttpStatusCode status = exception.getStatusCode();
        // 서비스에서 거절한 로그인·비밀번호 확인도 기록하되 실제 예외 메시지는 남기지 않는다.
        if (status.value() == 401 || status.value() == 403) {
            SecurityFailureLog.write(exchange, status.value(), status.value() == 401
                    ? SecurityFailureLog.Reason.SERVICE_AUTHENTICATION_REJECTED
                    : SecurityFailureLog.Reason.SERVICE_ACCESS_DENIED);
        }
        String message = exception.getReason();
        if (message == null || message.isBlank()) {
            message = "요청을 처리할 수 없습니다.";
        }
        return ApiResponse.respond(status, message, null);
    }

    @ExceptionHandler(Exception.class)
    public ResponseEntity<ApiResponse<Void>> handleUnexpected(Exception exception) {
        log.error("요청 처리 중 예기치 않은 오류 발생", exception);
        return ApiResponse.respond(HttpStatus.INTERNAL_SERVER_ERROR, "서버 오류가 발생했습니다.", null);
    }
}
