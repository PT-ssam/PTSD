package com.ptssam.backendapi.domain.sessions.service;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.util.StringUtils;
import org.springframework.web.reactive.function.client.ExchangeStrategies;
import org.springframework.web.reactive.function.client.WebClient;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Mono;

import java.net.URI;
import java.time.Duration;

@Service
public class SessionAudioProxyService {

    private static final int MAX_AUDIO_BYTES = 16 * 1024 * 1024;
    private static final Duration TIMEOUT = Duration.ofSeconds(15);

    private final WebClient ai;

    public SessionAudioProxyService(
            @Value("${app.ws.ai-url:}") String aiUrl,
            @Value("${app.document-jobs.dispatch.token:}") String token
    ) {
        if (!StringUtils.hasText(aiUrl)) {
            this.ai = null;
            return;
        }
        URI ws = URI.create(aiUrl.trim());
        String scheme = "wss".equalsIgnoreCase(ws.getScheme()) ? "https" : "http";
        String base = scheme + "://" + ws.getAuthority();
        var builder = WebClient.builder()
                .baseUrl(base)
                .exchangeStrategies(ExchangeStrategies.builder()
                        .codecs(cfg -> cfg.defaultCodecs().maxInMemorySize(MAX_AUDIO_BYTES))
                        .build());
        if (StringUtils.hasText(token)) {
            builder.defaultHeader(HttpHeaders.AUTHORIZATION, "Bearer " + token.trim());
        }
        this.ai = builder.build();
    }

    public Mono<byte[]> fetchTurnAudio(long sessionId, String turnId) {
        if (ai == null) {
            return Mono.error(new ResponseStatusException(HttpStatus.NOT_FOUND, "녹음 파일을 찾을 수 없습니다."));
        }
        if (!StringUtils.hasText(turnId) || turnId.length() > 64 || !turnId.matches("[A-Za-z0-9._-]+")) {
            return Mono.error(new ResponseStatusException(HttpStatus.BAD_REQUEST, "올바르지 않은 턴 ID입니다."));
        }
        return ai.get()
                .uri("/internal/sessions/{sessionId}/turns/{turnId}/audio", sessionId, turnId)
                .exchangeToMono(resp -> {
                    if (resp.statusCode().is2xxSuccessful()) {
                        return resp.bodyToMono(byte[].class);
                    }
                    if (resp.statusCode().value() == 404) {
                        return resp.releaseBody().then(Mono.error(
                                new ResponseStatusException(HttpStatus.NOT_FOUND, "녹음 파일을 찾을 수 없습니다.")));
                    }
                    return resp.releaseBody().then(Mono.error(
                            new ResponseStatusException(HttpStatus.BAD_GATEWAY, "녹음 파일을 불러오지 못했습니다.")));
                })
                .timeout(TIMEOUT);
    }
}
