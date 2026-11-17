package com.ptssam.backendapi.global.security;

import com.ptssam.backendapi.global.response.ApiResponse;
import lombok.RequiredArgsConstructor;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.stereotype.Component;
import org.springframework.web.server.ServerWebExchange;
import reactor.core.publisher.Mono;
import tools.jackson.databind.ObjectMapper;

@Component
@RequiredArgsConstructor
public class SecurityErrorResponse {

    private final ObjectMapper objectMapper;

    public Mono<Void> write(ServerWebExchange exchange, HttpStatus status, String message,
                            SecurityFailureLog.Reason reason) {
        return Mono.defer(() -> {
            SecurityFailureLog.write(exchange, status.value(), reason);
            var response = exchange.getResponse();
            response.setStatusCode(status);
            response.getHeaders().setContentType(MediaType.APPLICATION_JSON);
            byte[] body = objectMapper.writeValueAsBytes(ApiResponse.of(status, message, null));
            return response.writeWith(Mono.just(response.bufferFactory().wrap(body)));
        });
    }
}
