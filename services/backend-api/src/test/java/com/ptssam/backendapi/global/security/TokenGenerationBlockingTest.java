package com.ptssam.backendapi.global.security;

import com.ptssam.backendapi.domain.user.entity.User;
import com.ptssam.backendapi.domain.user.repository.UserRepository;
import com.ptssam.backendapi.global.config.BlockHoundConfig;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import reactor.core.publisher.Mono;
import reactor.core.scheduler.Schedulers;
import reactor.test.StepVerifier;

import java.time.Duration;
import java.time.OffsetDateTime;

import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

@DisplayName("[공통] 인증 · 토큰 생성 블로킹 격리")
class TokenGenerationBlockingTest {
    static { BlockHoundConfig.installBlockHound(); }
    private JwtService jwt;
    private RefreshTokenStore store;
    private UserRepository users;
    private TokenService service;
    private final User user = User.builder().id(7L).build();

    @BeforeEach void setUp() {
        jwt = mock(JwtService.class);
        store = mock(RefreshTokenStore.class);
        users = mock(UserRepository.class);
        service = new TokenService(jwt, store, users);
        when(jwt.createAccessToken(7L, 0)).thenReturn("access");
        when(jwt.createRefreshToken(7L, 0)).thenAnswer(invocation -> {
            // OS 난수 버퍼가 우연히 준비됐는지에 의존하지 않는 블로킹 대조군.
            // 호출 스레드를 잘못 선택하면 BlockHound가 실패시킨다.
            Thread.sleep(5);
            return new JwtService.RefreshToken("new-id", "new-refresh", OffsetDateTime.now().plusDays(7));
        });
    }

    @Test @DisplayName("논블로킹 스레드에서 로그인 발급을 호출해도 블로킹 생성은 격리된다")
    void issueFromNonBlockingThread() {
        when(store.save(eq("new-id"), eq(7L), any())).thenReturn(Mono.empty());
        verifyTokens(service.issueTokens(user).subscribeOn(Schedulers.parallel()));
        verify(store).save(eq("new-id"), eq(7L), any());
    }

    @Test @DisplayName("DB 결과가 논블로킹 스레드로 돌아와도 재발급 생성을 격리한다")
    void refreshAfterNonBlockingDatabaseCallback() {
        when(jwt.validateRefreshToken("old-refresh")).thenReturn(new JwtService.RefreshClaims(7L, "old-id", 0));
        when(users.findById(7L)).thenReturn(Mono.just(user).publishOn(Schedulers.parallel()));
        when(store.rotate(eq("old-id"), eq("new-id"), eq(7L), any())).thenReturn(Mono.just(true));
        verifyTokens(service.refreshTokens("old-refresh"));
        verify(store).rotate(eq("old-id"), eq("new-id"), eq(7L), any());
    }

    private void verifyTokens(Mono<TokenService.TokenPair> result) {
        StepVerifier.create(result)
                .expectNextMatches(tokens -> tokens.accessToken().equals("access")
                        && tokens.refreshToken().equals("new-refresh"))
                .expectComplete().verify(Duration.ofSeconds(5));
    }
}
