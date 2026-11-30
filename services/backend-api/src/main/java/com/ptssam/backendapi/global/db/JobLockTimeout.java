package com.ptssam.backendapi.global.db;

import io.r2dbc.spi.R2dbcException;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.stereotype.Component;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Mono;

@Component
public class JobLockTimeout {
    private final DatabaseClient database;
    private final String timeout;

    public JobLockTimeout(DatabaseClient database, @Value("${app.document-jobs.lock-timeout-ms}") long millis) {
        if (millis <= 0) throw new IllegalArgumentException("작업 잠금 대기 제한은 양수여야 합니다.");
        this.database = database;
        this.timeout = millis + "ms";
    }

    // 작업 트랜잭션의 연결에만 적용한다. 풀로 반환된 연결에는 잠금 제한이 남지 않는다.
    public <T> Mono<T> apply(Mono<T> operation, String retryMessage) {
        return database.sql("SELECT set_config('lock_timeout', :timeout, true)")
                .bind("timeout", timeout).mapValue(String.class).one().then(operation)
                .onErrorMap(JobLockTimeout::isLockUnavailable,
                        error -> new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE, retryMessage, error));
    }

    private static boolean isLockUnavailable(Throwable error) {
        for (Throwable cause = error; cause != null; cause = cause.getCause()) {
            if (cause instanceof R2dbcException r2dbc && "55P03".equals(r2dbc.getSqlState())) return true;
        }
        return false;
    }
}
