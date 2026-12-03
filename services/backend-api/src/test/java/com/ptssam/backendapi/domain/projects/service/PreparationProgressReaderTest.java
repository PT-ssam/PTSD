package com.ptssam.backendapi.domain.projects.service;

import com.ptssam.backendapi.domain.projects.dto.ProgressRead;
import org.junit.jupiter.api.Test;
import org.springframework.data.redis.core.ReactiveStringRedisTemplate;
import org.springframework.data.redis.core.ReactiveValueOperations;
import reactor.core.publisher.Mono;

import java.util.Arrays;
import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.*;

class PreparationProgressReaderTest {
    private final ReactiveStringRedisTemplate redis = mock();
    private final ReactiveValueOperations<String, String> values = mock();
    private final PreparationProgressReader reader = new PreparationProgressReader(redis);

    private ProgressRead<Integer> read(String key) {
        return new ProgressRead<>(key, p -> p == null ? -1 : p);
    }

    @Test void readsOnlyDistinctActiveKeysAndPreservesResponseOrder() {
        var keys = List.of("active", "missing", "malformed", "invalid");
        when(redis.opsForValue()).thenReturn(values);
        when(values.multiGet(keys)).thenReturn(Mono.just(Arrays.asList("92", null, "x", "100")));
        assertThat(reader.read(List.of(read(null), read("active"), read("missing"), read("active"),
                read("malformed"), read("invalid"))).block()).containsExactly(-1, 92, -1, 92, -1, -1);
        verify(values).multiGet(keys);
        verifyNoMoreInteractions(values);
    }

    @Test void skipsRedisWhenDatabaseDeterminesAllResponses() {
        assertThat(reader.readOne(read(null)).block()).isEqualTo(-1);
        verifyNoInteractions(redis);
    }

    @Test void failsOpenOnRedisError() {
        when(redis.opsForValue()).thenReturn(values);
        when(values.multiGet(List.of("active"))).thenReturn(Mono.error(new IllegalStateException()));
        assertThat(reader.readOne(read("active")).block()).isEqualTo(-1);
    }
}
