package com.ptssam.backendapi.global.response;

import com.ptssam.backendapi.global.security.SecurityFailureLog.Reason;

import com.ptssam.backendapi.global.exception.GlobalExceptionHandler;
import com.ptssam.backendapi.global.security.SecurityErrorResponse;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpStatus;
import org.springframework.mock.http.server.reactive.MockServerHttpRequest;
import org.springframework.mock.web.server.MockServerWebExchange;
import tools.jackson.databind.json.JsonMapper;

import java.time.Duration;
import java.time.Instant;

import static org.junit.jupiter.api.Assertions.*;

class ErrorResponseTest {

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
