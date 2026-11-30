package com.ptssam.backendapi.global.response;

import com.ptssam.backendapi.global.exception.GlobalExceptionHandler;
import com.ptssam.backendapi.global.security.SecurityErrorResponse;
import com.ptssam.backendapi.global.security.SecurityFailureLog.Reason;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpStatus;
import org.springframework.mock.http.server.reactive.MockServerHttpRequest;
import org.springframework.mock.web.server.MockServerWebExchange;
import tools.jackson.databind.json.JsonMapper;

import java.time.Duration;
import java.time.Instant;

import static org.junit.jupiter.api.Assertions.*;

@DisplayName("[공통] API · 권한 오류·예외 응답")
class ErrorResponseTest {

    @DisplayName("접근 권한 거절 → 403·공통 오류 응답 반환")
    @Test
    void accessDeniedResponseUsesCommonFormat() {
        var mapper = new JsonMapper();
        var exchange = MockServerWebExchange.from(MockServerHttpRequest.get("/protected").build());

        new SecurityErrorResponse(mapper)
                .write(exchange, HttpStatus.FORBIDDEN, "접근 권한이 없습니다.", Reason.ACCESS_DENIED)
                .block(Duration.ofSeconds(5));

        assertEquals(HttpStatus.FORBIDDEN, exchange.getResponse().getStatusCode());
        var body = mapper.readTree(exchange.getResponse().getBodyAsString().block(Duration.ofSeconds(5)));
        assertEquals(403, body.path("status").intValue());
        assertEquals("접근 권한이 없습니다.", body.path("message").stringValue());
        assertTrue(body.has("data"));
        assertTrue(body.path("data").isNull());
        assertNotNull(Instant.parse(body.path("timestamp").stringValue()));
    }

    @DisplayName("예상하지 못한 예외 → 500·내부 오류 메시지 비노출")
    @Test
    void unexpectedExceptionDoesNotExposeInternalMessage() {
        var response = new GlobalExceptionHandler().handleUnexpected(new RuntimeException("internal detail"));

        assertEquals(HttpStatus.INTERNAL_SERVER_ERROR, response.getStatusCode());
        assertNotNull(response.getBody());
        assertEquals(500, response.getBody().status());
        assertEquals("서버 오류가 발생했습니다.", response.getBody().message());
        assertNull(response.getBody().data());
        assertNotNull(Instant.parse(response.getBody().timestamp()));
    }
}
