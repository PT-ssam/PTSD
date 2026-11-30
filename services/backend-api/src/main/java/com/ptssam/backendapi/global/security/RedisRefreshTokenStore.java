package com.ptssam.backendapi.global.security;

import lombok.RequiredArgsConstructor;
import org.springframework.data.redis.core.ReactiveStringRedisTemplate;
import org.springframework.data.redis.core.script.RedisScript;
import org.springframework.stereotype.Repository;
import reactor.core.publisher.Mono;

import java.time.Duration;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.util.List;

@Repository
@RequiredArgsConstructor
public class RedisRefreshTokenStore implements RefreshTokenStore{
    private final ReactiveStringRedisTemplate redisTemplate;

    /*
     * 기존 토큰 확인 → 새 토큰 저장 → 기존 토큰 삭제를
     * Redis에서 하나의 작업으로 실행한다.
     *
     * 반환값:
     *  1: 교체 성공
     *  0: 기존 토큰 없음 또는 사용자 불일치
     * -1: 새 토큰 ID 충돌
     */
    private static final RedisScript<Long> ROTATE_SCRIPT = RedisScript.of(
            """
            local currentUserId = redis.call('GET', KEYS[1])

            if currentUserId ~= ARGV[1] then
                return 0
            end

            if redis.call('EXISTS', KEYS[2]) == 1 then
                return -1
            end

            redis.call('SET', KEYS[2], ARGV[1], 'PX', ARGV[2])
            redis.call('DEL', KEYS[1])

            return 1
            """,
            Long.class
    );

    @Override
    public Mono<Void> save(
            String tokenId,
            Long userId,
            OffsetDateTime expiresAt
    ) {
        return Mono.defer(() -> {
            Duration ttl = remainingTime(expiresAt);

            return redisTemplate.opsForValue()
                    .setIfAbsent(key(userId, tokenId), userId.toString(), ttl)
                    .flatMap(saved -> {
                        if (!saved) {
                            return Mono.error(new IllegalStateException(
                                    "리프레시 토큰 ID가 이미 존재합니다."
                            ));
                        }

                        return Mono.<Void>empty();
                    });
        });
    }

    @Override
    public Mono<Boolean> rotate(
            String oldTokenId,
            String newTokenId,
            Long userId,
            OffsetDateTime newExpiresAt
    ) {
        return Mono.defer(() -> {
            Duration ttl = remainingTime(newExpiresAt);

            return redisTemplate.execute(
                            ROTATE_SCRIPT,
                            List.of(
                                    key(userId, oldTokenId),
                                    key(userId, newTokenId)
                            ),
                            userId.toString(),
                            Long.toString(ttl.toMillis())
                    )
                    .single()
                    .flatMap(result -> {
                        if (result == -1L) {
                            return Mono.error(new IllegalStateException(
                                    "새 리프레시 토큰 ID가 이미 존재합니다."
                            ));
                        }

                        return Mono.just(result == 1L);
                    });
        });
    }

    @Override
    public Mono<Void> delete(String tokenId, Long userId) {
        return redisTemplate.delete(key(userId, tokenId))
                .then();
    }

    private String key(Long userId, String tokenId) {
        return "ptssam:auth:refresh:{" + userId + "}:" + tokenId;
    }

    private Duration remainingTime(OffsetDateTime expiresAt) {
        Duration ttl = Duration.between(
                OffsetDateTime.now(ZoneOffset.UTC),
                expiresAt
        );

        if (ttl.toMillis() <= 0) {
            throw new IllegalArgumentException(
                    "리프레시 토큰 만료시각이 올바르지 않습니다."
            );
        }

        return ttl;
    }
}
