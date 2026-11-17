package com.ptssam.backendapi.global.security;

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Nested;
import org.junit.jupiter.api.Test;
import org.springframework.data.redis.connection.lettuce.LettuceConnectionFactory;
import org.springframework.data.redis.core.ReactiveStringRedisTemplate;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

import java.time.Duration;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.ThreadLocalRandom;

import static org.junit.jupiter.api.Assertions.*;

@DisplayName("[저장소] 인증 · 리프레시 토큰")
class RedisRefreshTokenStoreIntegrationTest {
    private static final Duration TIMEOUT = Duration.ofSeconds(10);
    private LettuceConnectionFactory factory;
    private ReactiveStringRedisTemplate redis;
    private RedisRefreshTokenStore store;
    private final List<String> keys = new ArrayList<>();
    private long userId;

    @BeforeEach void setUp() {
        // 실행 중인 로컬 Redis. 무작위 테스트 키만 쓰고 해당 키만 삭제한다. FLUSHDB 금지.
        factory = new LettuceConnectionFactory("localhost", 6379);
        factory.afterPropertiesSet();
        factory.start();
        redis = new ReactiveStringRedisTemplate(factory);
        store = new RedisRefreshTokenStore(redis);
        userId = ThreadLocalRandom.current().nextLong(1_000_000_000_000L, 2_000_000_000_000L);
    }

    @AfterEach void cleanUp() {
        try {
            if (!keys.isEmpty()) redis.delete(Flux.fromIterable(keys)).block(TIMEOUT);
        } finally {
            factory.destroy();
        }
    }

    @Nested
    @DisplayName("토큰 저장 · TTL")
    class Storage {

        @Test @DisplayName("JWT 원문 대신 사용자 ID를 저장하고 만료 TTL을 설정한다")
        void savesWithTtl() {
            String id = tokenId();
            store.save(id, userId, expiresAt()).block(TIMEOUT);
            assertEquals(Long.toString(userId), redis.opsForValue().get(key(userId, id)).block(TIMEOUT));
            Duration ttl = redis.getExpire(key(userId, id)).block(TIMEOUT);
            assertNotNull(ttl);
            assertTrue(ttl.toSeconds() > 50 && ttl.toSeconds() <= 60);
        }

        @Test @DisplayName("동일 JTI를 덮어쓰지 않는다")
        void rejectsDuplicate() {
            String id = tokenId();
            store.save(id, userId, expiresAt()).block(TIMEOUT);
            assertThrows(IllegalStateException.class, () -> store.save(id, userId, expiresAt()).block(TIMEOUT));
        }
    }

    @Nested
    @DisplayName("토큰 교체 · 원자성")
    class Rotation {

        @Test @DisplayName("교체 후 이전 토큰은 사라지고 재사용할 수 없다")
        void rotatesAndRejectsReplay() {
            String old = tokenId(), next = tokenId(), replay = tokenId();
            store.save(old, userId, expiresAt()).block(TIMEOUT);
            assertEquals(true, store.rotate(old, next, userId, expiresAt()).block(TIMEOUT));
            assertNull(redis.opsForValue().get(key(userId, old)).block(TIMEOUT));
            assertEquals(Long.toString(userId), redis.opsForValue().get(key(userId, next)).block(TIMEOUT));
            assertEquals(false, store.rotate(old, replay, userId, expiresAt()).block(TIMEOUT));
            assertEquals(false, redis.hasKey(key(userId, replay)).block(TIMEOUT));
            assertTrue(redis.getExpire(key(userId, next)).block(TIMEOUT).toSeconds() > 50);
        }

        @Test @DisplayName("같은 토큰을 동시에 재발급해도 한 요청만 성공한다")
        void concurrentRotation() {
            String old = tokenId(), first = tokenId(), second = tokenId();
            store.save(old, userId, expiresAt()).block(TIMEOUT);
            var results = Flux.merge(store.rotate(old, first, userId, expiresAt()),
                            store.rotate(old, second, userId, expiresAt()))
                    .collectList().block(TIMEOUT);
            assertNotNull(results);
            assertEquals(1, results.stream().filter(Boolean::booleanValue).count());
            long newKeys = List.of(first, second).stream()
                    .filter(id -> Boolean.TRUE.equals(redis.hasKey(key(userId, id)).block(TIMEOUT))).count();
            assertEquals(1, newKeys);
        }

        @Test @DisplayName("새 JTI 충돌 시 기존 토큰과 충돌한 값을 보존한다")
        void collisionPreservesOldToken() {
            String old = tokenId(), next = tokenId();
            store.save(old, userId, expiresAt()).block(TIMEOUT);
            redis.opsForValue().set(key(userId, next), "existing", Duration.ofMinutes(1)).block(TIMEOUT);
            assertThrows(IllegalStateException.class,
                    () -> store.rotate(old, next, userId, expiresAt()).block(TIMEOUT));
            assertEquals(Long.toString(userId), redis.opsForValue().get(key(userId, old)).block(TIMEOUT));
            assertEquals("existing", redis.opsForValue().get(key(userId, next)).block(TIMEOUT));
        }

        @Test @DisplayName("저장된 사용자 ID가 다르면 교체하지 않는다")
        void rejectsMismatchedOwner() {
            String old = tokenId(), next = tokenId();
            redis.opsForValue().set(key(userId, old), "other-user", Duration.ofMinutes(1)).block(TIMEOUT);
            assertEquals(false, store.rotate(old, next, userId, expiresAt()).block(TIMEOUT));
            assertEquals(false, redis.hasKey(key(userId, next)).block(TIMEOUT));
        }

        @Test @DisplayName("만료된 토큰은 재발급되지 않는다")
        void rejectsExpiredKey() {
            String old = tokenId(), next = tokenId();
            store.save(old, userId, expiresAt()).block(TIMEOUT);
            redis.expire(key(userId, old), Duration.ofMillis(1)).block(TIMEOUT);
            Boolean rotated = Mono.delay(Duration.ofMillis(30))
                    .then(store.rotate(old, next, userId, expiresAt())).block(TIMEOUT);
            assertEquals(false, rotated);
        }
    }

    @Nested
    @DisplayName("토큰 삭제 · 소유자 검증")
    class Deletion {

        @Test @DisplayName("로그아웃은 해당 사용자 키만 삭제한다")
        void deletesOnlyOwnedKey() {
            String id = tokenId();
            store.save(id, userId, expiresAt()).block(TIMEOUT);
            store.save(id, userId + 1, expiresAt()).block(TIMEOUT);
            key(userId + 1, id);
            store.delete(id, userId).block(TIMEOUT);
            assertEquals(false, redis.hasKey(key(userId, id)).block(TIMEOUT));
            assertEquals(true, redis.hasKey(key(userId + 1, id)).block(TIMEOUT));
        }
    }

    private String tokenId() {
        String id = "test-" + UUID.randomUUID();
        key(userId, id);
        return id;
    }

    private String key(long owner, String id) {
        String key = "ptssam:auth:refresh:{" + owner + "}:" + id;
        if (!keys.contains(key)) keys.add(key);
        return key;
    }

    private OffsetDateTime expiresAt() { return OffsetDateTime.now(ZoneOffset.UTC).plusSeconds(60); }
}
