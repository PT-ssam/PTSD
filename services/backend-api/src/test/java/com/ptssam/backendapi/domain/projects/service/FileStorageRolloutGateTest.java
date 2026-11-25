package com.ptssam.backendapi.domain.projects.service;

import com.ptssam.backendapi.global.config.FileStoragePaths;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpStatus;
import org.springframework.web.server.ResponseStatusException;
import reactor.netty.http.server.HttpServer;

import java.net.URI;
import java.time.Duration;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

@DisplayName("[내부통신] 파일 저장 경로 · AI 배포 호환성")
class FileStorageRolloutGateTest {
    @Test
    @DisplayName("버전 경로가 꺼져 있으면 구버전 AI에 경로 지원 여부를 묻지 않는다")
    void skipsCapabilityCheckForLegacyStorage() {
        var calls = new AtomicInteger();
        var server = HttpServer.create().host("127.0.0.1").port(0).handle((request, response) -> {
            calls.incrementAndGet();
            return response.status(404).send();
        }).bindNow();
        try {
            var paths = new FileStoragePaths(false, "dev/2026.11.25");
            var gate = new FileStorageRolloutGate(URI.create("ws://127.0.0.1:" + server.port()),
                    "test-token", paths);
            assertThat(paths.prefix()).isEmpty();
            gate.verify().block(Duration.ofSeconds(5));
            assertThat(calls).hasValue(0);
        } finally {
            server.disposeNow();
        }
    }

    @Test
    @DisplayName("기존 AI는 503으로 재시도 안내하고 버전 경로를 지원하면 통과한다")
    void waitsForCompatibleAi() {
        var ready = new AtomicBoolean();
        var server = HttpServer.create().host("127.0.0.1").port(0).handle((request, response) -> {
            if (!"/internal/file-embedding-jobs/storage-capability".equals(request.uri())
                    || !"Bearer test-token".equals(request.requestHeaders().get("Authorization"))) {
                return response.status(400).send();
            }
            return response.status(ready.get() ? 204 : 404).send();
        }).bindNow();
        try {
            var gate = new FileStorageRolloutGate(URI.create("ws://127.0.0.1:" + server.port()),
                    "test-token", new FileStoragePaths(true, "dev/2026.11.25"));
            assertThatThrownBy(() -> gate.verify().block(Duration.ofSeconds(5)))
                    .isInstanceOfSatisfying(ResponseStatusException.class,
                            error -> assertThat(error.getStatusCode()).isEqualTo(HttpStatus.SERVICE_UNAVAILABLE));
            ready.set(true);
            gate.verify().block(Duration.ofSeconds(5));
        } finally {
            server.disposeNow();
        }
    }
}
