package com.ptssam.backendapi.domain.fielddata.service;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.web.reactive.function.client.WebClient;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Mono;
import com.fasterxml.jackson.annotation.JsonProperty;

import java.time.Duration;
import java.util.List;
import java.util.Map;

@Component
class FieldQuestionEmbedding {
    static final String MODEL = "BAAI/bge-m3";
    private static final int DIMENSIONS = 1024;

    private final WebClient client;

    FieldQuestionEmbedding(@Value("${app.field-data.embedding-url:}") String url,
                           @Value("${app.field-data.embedding-token:}") String token) {
        if (url.isBlank() || token.isBlank()) {
            client = null;
            return;
        }
        String baseUrl = url.strip().replaceFirst("/+$", "").replaceFirst("/v1/embed$", "");
        client = WebClient.builder().baseUrl(baseUrl)
                .defaultHeaders(headers -> headers.setBearerAuth(token.strip()))
                .codecs(codecs -> codecs.defaultCodecs().maxInMemorySize(1024 * 1024))
                .build();
    }

    // 직접 입력한 질문만 기존 임베딩 서비스에 배치로 보낸다.
    Mono<List<String>> embed(List<String> questions) {
        if (client == null) return Mono.error(unavailable());
        return client.post().uri("/v1/embed").bodyValue(Map.of("texts", questions)).retrieve()
                .bodyToMono(EmbeddingResponse.class)
                .timeout(Duration.ofSeconds(20))
                .filter(response -> response.data() != null && response.data().size() == questions.size())
                .switchIfEmpty(Mono.error(unavailable()))
                .map(response -> response.data().stream().map(item -> {
                    if (!MODEL.equals(item.modelId()) || item.dimensions() != DIMENSIONS) throw unavailable();
                    return normalizeVector(item.vector());
                }).toList())
                .onErrorMap(error -> unavailable());
    }

    static String normalizeVector(List<Float> values) {
        if (values == null || values.size() != DIMENSIONS
                || values.stream().anyMatch(value -> value == null || !Float.isFinite(value))
                || values.stream().allMatch(value -> value == 0f)) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "올바른 1024차원 임베딩 벡터가 필요합니다.");
        }
        double norm = Math.sqrt(values.stream().mapToDouble(value -> (double) value * value).sum());
        return values.stream().map(value -> (float) (value / norm)).toList().toString();
    }

    private static ResponseStatusException unavailable() {
        return new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE, "현장 질문 임베딩을 만들지 못했습니다.");
    }

    record EmbeddingResponse(List<EmbeddingItem> data) {}
    record EmbeddingItem(@JsonProperty("model_id") String modelId, int dimensions, List<Float> vector) {}
}
