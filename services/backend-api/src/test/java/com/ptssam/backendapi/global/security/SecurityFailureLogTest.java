package com.ptssam.backendapi.global.security;

import ch.qos.logback.classic.Logger;
import ch.qos.logback.classic.spi.ILoggingEvent;
import ch.qos.logback.core.read.ListAppender;
import com.ptssam.backendapi.global.exception.GlobalExceptionHandler;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.slf4j.LoggerFactory;
import org.springframework.http.HttpStatus;
import org.springframework.mock.http.server.reactive.MockServerHttpRequest;
import org.springframework.mock.web.server.MockServerWebExchange;
import org.springframework.web.server.ResponseStatusException;
import tools.jackson.databind.json.JsonMapper;

import java.time.Duration;
import java.time.Instant;

import static org.junit.jupiter.api.Assertions.*;

@DisplayName("[공통] 인증 · 실패 로그")
class SecurityFailureLogTest {
    private final Logger logger = (Logger) LoggerFactory.getLogger(SecurityFailureLog.class);
    private final ListAppender<ILoggingEvent> appender = new ListAppender<>();

    @BeforeEach
    void capture() {
        appender.start();
        logger.addAppender(appender);
    }

    @AfterEach
    void detach() {
        logger.detachAppender(appender);
        appender.stop();
    }

    @Test
    @DisplayName("보안 오류는 사유를 기록하고 티켓·쿠키·토큰·본문을 로그에서 제외한다")
    void logsOnlySafeMetadata() {
        var exchange = MockServerWebExchange.from(MockServerHttpRequest
                .post("/api/user/login?ticket=secret-ticket")
                .header("Authorization", "Bearer secret-jwt")
                .header("Cookie", "refreshToken=secret-cookie")
                .body("{\"password\":\"secret-password\"}"));
        new SecurityErrorResponse(new JsonMapper()).write(exchange, HttpStatus.FORBIDDEN,
                "CSRF 토큰이 없거나 유효하지 않습니다.", SecurityFailureLog.Reason.INVALID_CSRF_TOKEN)
                .block(Duration.ofSeconds(5));
        assertEquals(1, appender.list.size());
        assertEquals("method=POST path=/api/user/login status=403 reason=INVALID_CSRF_TOKEN",
                appender.list.getFirst().getFormattedMessage());
        assertNull(appender.list.getFirst().getThrowableProxy());
        var body = new JsonMapper().readTree(exchange.getResponse().getBodyAsString().block());
        assertEquals(403, body.path("status").intValue());
        String timestamp = body.path("timestamp").stringValue();
        assertTrue(timestamp.endsWith("Z"));
        assertNotNull(Instant.parse(timestamp));
    }

    @Test
    @DisplayName("동일 요청이 여러 실패 처리기를 거쳐도 로그는 한 번만 남긴다")
    void logsOncePerExchange() {
        var exchange = MockServerWebExchange.from(MockServerHttpRequest.get("/api/user/me"));
        SecurityFailureLog.write(exchange, 401, SecurityFailureLog.Reason.AUTHENTICATION_REQUIRED);
        new GlobalExceptionHandler().handleStatus(new ResponseStatusException(HttpStatus.UNAUTHORIZED,
                "secret-exception"), exchange);
        assertEquals(1, appender.list.size());
    }

    @Test
    @DisplayName("서비스 인증 실패도 예외 원문 없이 기록하고 기존 응답을 유지한다")
    void logsServiceRejection() {
        var exchange = MockServerWebExchange.from(MockServerHttpRequest.post("/api/user/login"));
        var response = new GlobalExceptionHandler().handleStatus(
                new ResponseStatusException(HttpStatus.UNAUTHORIZED, "로그인 실패"), exchange);
        assertEquals("로그인 실패", response.getBody().message());
        assertEquals("method=POST path=/api/user/login status=401 reason=SERVICE_AUTHENTICATION_REJECTED",
                appender.list.getFirst().getFormattedMessage());
    }

    @Test
    @DisplayName("일반 입력 오류는 인증 실패 로그로 기록하지 않는다")
    void ignoresNonSecurityStatus() {
        new GlobalExceptionHandler().handleStatus(new ResponseStatusException(HttpStatus.BAD_REQUEST),
                MockServerWebExchange.from(MockServerHttpRequest.post("/api/project")));
        assertTrue(appender.list.isEmpty());
    }
}
