package com.ptssam.backendapi.global.security;

import com.ptssam.backendapi.domain.user.entity.User;
import com.ptssam.backendapi.domain.user.repository.UserRepository;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Nested;
import org.junit.jupiter.api.Test;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Mono;
import reactor.test.StepVerifier;

import java.time.Duration;
import java.time.OffsetDateTime;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

@DisplayName("[서비스] 인증 · 토큰 발급·교체·삭제")
class TokenServiceTest {
    private final JwtService jwt = JwtServiceTest.service();
    private RefreshTokenStore store;
    private UserRepository users;
    private TokenService service;
    private final User user = User.builder().id(7L).email("auth@example.invalid").build();

    @BeforeEach void setUp() {
        store = mock(RefreshTokenStore.class);
        users = mock(UserRepository.class);
        service = new TokenService(jwt, store, users);
    }

    @Nested
    @DisplayName("로그인 · 토큰 발급")
    class Issuance {

        @Test @DisplayName("로그인 시 서명된 토큰 쌍을 발급하고 JTI만 저장한다")
        void issueTokens() {
            when(store.save(anyString(), eq(7L), any())).thenReturn(Mono.empty());
            var pair = service.issueTokens(user).block(Duration.ofSeconds(5));
            assertNotNull(pair);
            assertEquals(7L, jwt.validateAccessToken(pair.accessToken()).userId());
            var refresh = jwt.validateRefreshToken(pair.refreshToken());
            verify(store).save(refresh.tokenId(), 7L, pair.refreshExpiresAt());
            verifyNoInteractions(users);
        }
    }

    @Nested
    @DisplayName("재발급 · 토큰 교체")
    class Refresh {

        @Test @DisplayName("재발급 시 새 리프레시 토큰으로 원자적 교체를 요청한다")
        void rotatesToken() {
            var old = jwt.createRefreshToken(7L, 0);
            when(users.findById(7L)).thenReturn(Mono.just(user));
            when(store.rotate(eq(old.tokenId()), anyString(), eq(7L), any())).thenReturn(Mono.just(true));
            var pair = service.refreshTokens(old.token()).block(Duration.ofSeconds(5));
            assertNotNull(pair);
            assertNotEquals(old.token(), pair.refreshToken());
            assertEquals(7L, jwt.validateAccessToken(pair.accessToken()).userId());
            verify(store).rotate(old.tokenId(), jwt.validateRefreshToken(pair.refreshToken()).tokenId(),
                    7L, pair.refreshExpiresAt());
        }

        @Test @DisplayName("저장소에 없거나 이미 소비된 토큰은 401이다")
        void rejectsConsumedToken() {
            var old = jwt.createRefreshToken(7L, 0);
            when(users.findById(7L)).thenReturn(Mono.just(user));
            when(store.rotate(anyString(), anyString(), eq(7L), any())).thenReturn(Mono.just(false));
            assertUnauthorized(service.refreshTokens(old.token()));
        }

        @Test @DisplayName("사용자가 없으면 교체하지 않는다")
        void rejectsMissingUser() {
            when(users.findById(7L)).thenReturn(Mono.empty());
            assertUnauthorized(service.refreshTokens(jwt.createRefreshToken(7L, 0).token()));
            verifyNoInteractions(store);
        }

        @Test @DisplayName("탈퇴한 사용자는 재발급할 수 없다")
        void rejectsDeletedUser() {
            when(users.findById(7L)).thenReturn(Mono.just(User.builder().id(7L)
                    .deletedAt(OffsetDateTime.now()).build()));
            assertUnauthorized(service.refreshTokens(jwt.createRefreshToken(7L, 0).token()));
            verifyNoInteractions(store);
        }

        @Test @DisplayName("없는 쿠키와 액세스 토큰은 DB·Redis 조회 전에 거절한다")
        void rejectsInvalidBeforeStorage() {
            assertUnauthorized(service.refreshTokens(null));
            assertUnauthorized(service.refreshTokens(jwt.createAccessToken(7L, 0)));
            verifyNoInteractions(users, store);
        }
    }

    @Nested
    @DisplayName("로그아웃 · 토큰 삭제")
    class Logout {

        @Test @DisplayName("로그아웃 시 해당 사용자·토큰 ID를 삭제한다")
        void logoutDeletesToken() {
            var token = jwt.createRefreshToken(7L, 0);
            when(store.delete(token.tokenId(), 7L)).thenReturn(Mono.empty());
            StepVerifier.create(service.logout(token.token())).verifyComplete();
            verify(store).delete(token.tokenId(), 7L);
        }

        @Test @DisplayName("쿠키가 없거나 잘못돼도 로그아웃은 멱등적이다")
        void logoutWithoutValidToken() {
            StepVerifier.create(service.logout(null)).verifyComplete();
            StepVerifier.create(service.logout(" ")).verifyComplete();
            StepVerifier.create(service.logout("broken")).verifyComplete();
            verifyNoInteractions(store, users);
        }

        @Test @DisplayName("Redis 장애를 로그아웃 성공으로 숨기지 않는다")
        void storageFailurePropagates() {
            var token = jwt.createRefreshToken(7L, 0);
            when(store.delete(token.tokenId(), 7L)).thenReturn(Mono.error(new IllegalStateException("redis unavailable")));
            StepVerifier.create(service.logout(token.token())).expectError(IllegalStateException.class).verify();
        }
    }

    private void assertUnauthorized(Mono<?> result) {
        StepVerifier.create(result).expectErrorSatisfies(error -> {
            assertInstanceOf(ResponseStatusException.class, error);
            assertEquals(401, ((ResponseStatusException) error).getStatusCode().value());
        }).verify(Duration.ofSeconds(5));
    }
}
