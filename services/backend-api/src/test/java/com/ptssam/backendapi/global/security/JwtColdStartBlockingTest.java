package com.ptssam.backendapi.global.security;

import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.Tag;
import com.ptssam.backendapi.global.config.BlockHoundConfig;
import reactor.core.publisher.Mono;
import reactor.core.scheduler.Schedulers;
import reactor.test.StepVerifier;

import java.time.Duration;

@DisplayName("Auth · 최초 JWT 검증 BlockHound 회귀")
@Tag("cold-start")
class JwtColdStartBlockingTest {
    @Test
    @DisplayName("최초 리프레시 검증이 이벤트 루프에서 JAR 파일을 읽지 않아야 한다")
    void firstRefreshValidationMustNotBlock() {
        // 다른 테스트의 JJWT 초기화로 결함이 가려지지 않도록 이 클래스만 별도 실행한다.
        BlockHoundConfig.installBlockHound();
        JwtService jwt = JwtServiceTest.service();
        var token = jwt.createRefreshToken(7L);
        StepVerifier.create(Mono.fromCallable(() -> jwt.validateRefreshToken(token.token()))
                        .subscribeOn(Schedulers.parallel()))
                .expectNextMatches(claims -> claims.userId().equals(7L))
                .expectComplete()
                .verify(Duration.ofSeconds(10));
    }
}
