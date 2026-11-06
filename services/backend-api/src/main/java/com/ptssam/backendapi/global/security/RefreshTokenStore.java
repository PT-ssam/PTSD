package com.ptssam.backendapi.global.security;

import reactor.core.publisher.Mono;

import java.time.OffsetDateTime;

public interface RefreshTokenStore {

    // redis에 로그인시 새 토큰 저장
    Mono<Void> save(
            String tokenId,
            Long userId,
            OffsetDateTime expiresAt
    );

    // 재발급 시 기존 토큰 검증·삭제와 새 토큰 저장
    Mono<Boolean> rotate(
            String oldTokenId,
            String newTokenId,
            Long userId,
            OffsetDateTime newExpiresAt
    );

    // 로그아웃 시 현재 토큰 삭제
    Mono<Void> delete(String tokenId, Long userId);
}
