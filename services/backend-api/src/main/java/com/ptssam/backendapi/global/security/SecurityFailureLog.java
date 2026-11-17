package com.ptssam.backendapi.global.security;

import lombok.extern.slf4j.Slf4j;
import org.springframework.web.server.ServerWebExchange;

@Slf4j
public final class SecurityFailureLog {
    private static final String LOGGED = SecurityFailureLog.class.getName() + ".logged";

    private SecurityFailureLog() {}

    public enum Reason {
        AUTHENTICATION_REQUIRED, INVALID_ACCESS_TOKEN, INVALID_CSRF_TOKEN,
        ACCESS_DENIED, INVALID_WS_TICKET, INVALID_WS_ORIGIN, WS_UPGRADE_REQUIRED,
        INVALID_SERVICE_TOKEN, SERVICE_AUTHENTICATION_REJECTED, SERVICE_ACCESS_DENIED
    }

    // 실패당 한 번만 기록한다. 쿼리·헤더·본문·예외 메시지는 비밀값을 포함할 수 있어 읽지 않는다.
    public static void write(ServerWebExchange exchange, int status, Reason reason) {
        if (exchange.getAttributes().putIfAbsent(LOGGED, Boolean.TRUE) != null) {
            return;
        }
        String path = exchange.getRequest().getURI().getRawPath()
                .replaceAll("[\\p{Cntrl}]", "_");
        if (path.length() > 200) {
            path = path.substring(0, 200);
        }
        log.warn("method={} path={} status={} reason={}",
                exchange.getRequest().getMethod(), path, status, reason);
    }
}
