package com.ptssam.backendapi.domain.projects.service;

import com.ptssam.backendapi.domain.projects.dto.ProgressRead;
import lombok.RequiredArgsConstructor;
import org.springframework.data.redis.core.ReactiveStringRedisTemplate;
import org.springframework.stereotype.Component;
import reactor.core.publisher.Mono;

import java.time.Duration;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.Objects;
import java.util.regex.Pattern;

@Component
@RequiredArgsConstructor
public class PreparationProgressReader {
    private static final Pattern PERCENT = Pattern.compile("[0-9]{1,2}");
    private final ReactiveStringRedisTemplate redis;

    public static String questionTrackingKey(UUID job, Integer attempt) {
        return "question:" + job + ":" + attempt;
    }

    public <T> Mono<List<T>> read(List<ProgressRead<T>> rows) {
        var keys = rows.stream().map(ProgressRead::key).filter(Objects::nonNull).distinct().toList();
        Mono<Map<String, Integer>> values = keys.isEmpty() ? Mono.just(Map.of())
                : redis.opsForValue().multiGet(keys).timeout(Duration.ofMillis(300))
                        .map(raw -> {
                            Map<String, Integer> parsed = new HashMap<>();
                            for (int i = 0; i < keys.size(); i++) {
                                String value = raw.get(i);
                                if (value != null && PERCENT.matcher(value).matches()) {
                                    parsed.put(keys.get(i), Integer.parseInt(value));
                                }
                            }
                            return parsed;
                        }).onErrorReturn(Map.of());
        return values.map(progress -> rows.stream().map(row ->
                row.resolve().apply(row.key() == null ? null : progress.get(row.key()))).toList());
    }

    public <T> Mono<T> readOne(ProgressRead<T> row) {
        return read(List.of(row)).map(List::getFirst);
    }
}
