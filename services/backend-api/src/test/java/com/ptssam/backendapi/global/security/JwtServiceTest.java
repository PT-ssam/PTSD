package com.ptssam.backendapi.global.security;

import io.jsonwebtoken.Jwts;
import io.jsonwebtoken.io.Decoders;
import io.jsonwebtoken.security.Keys;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Nested;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.MethodSource;
import org.junit.jupiter.api.Named;
import org.springframework.security.authentication.BadCredentialsException;
import org.springframework.web.server.ResponseStatusException;

import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.util.Base64;
import java.util.Date;

import java.util.stream.Stream;

import static org.junit.jupiter.api.Assertions.*;

@DisplayName("[공통] 인증 · JWT 발급·검증")
class JwtServiceTest {
    // 테스트 전용 공개 키. 운영 설정을 읽거나 사용하지 않는다.
    static final String ACCESS = Base64.getEncoder().encodeToString(
            "test-only-access-secret-32-bytes!!".getBytes(StandardCharsets.UTF_8));
    static final String REFRESH = Base64.getEncoder().encodeToString(
            "test-only-refresh-secret-32-bytes!".getBytes(StandardCharsets.UTF_8));
    static JwtService service() { return new JwtService(ACCESS, REFRESH, 900, 604800); }
    private final JwtService jwt = service();

    static Stream<Named<String>> malformedTokenCases() {
        return Stream.of(
                Named.of("토큰 null", null),
                Named.of("빈 토큰", ""),
                Named.of("공백 토큰", " "),
                Named.of("JWT 형식 아님", "not-a-jwt"),
                Named.of("깨진 JWT", "a.b.c"));
    }

    @Nested
    @DisplayName("토큰 발급")
    class Issuance {

        @Test @DisplayName("액세스 토큰에서 사용자 ID와 인증 버전을 검증한다")
        void accessRoundTrip() {
            var claims = jwt.validateAccessToken(jwt.createAccessToken(7L, 3));
            assertEquals(7L, claims.userId());
            assertEquals(3, claims.authVersion());
            assertTrue(claims.expiresAt().isAfter(Instant.now()));
        }

        @Test @DisplayName("리프레시 토큰은 7일 만료와 고유 ID를 갖는다")
        void refreshRoundTrip() {
            var token = jwt.createRefreshToken(7L, 3);
            var claims = jwt.validateRefreshToken(token.token());
            assertEquals(7L, claims.userId());
            assertEquals(3, claims.authVersion());
            assertEquals(token.tokenId(), claims.tokenId());
            assertNotEquals(token.tokenId(), jwt.createRefreshToken(7L, 0).tokenId());
            long seconds = token.expiresAt().toEpochSecond() - Instant.now().getEpochSecond();
            assertTrue(seconds >= 604795 && seconds <= 604800);
        }
    }

    @Nested
    @DisplayName("인증 버전 검증")
    class AuthVersion {

        @Test @DisplayName("버전 클레임이 없는 구버전 JWT는 버전 0으로 읽는다")
        void treatsLegacyTokensAsVersionZero() {
            assertEquals(0, jwt.validateAccessToken(signed(ACCESS, "access", "7", null, 60L)).authVersion());
            assertEquals(0, jwt.validateRefreshToken(signed(REFRESH, "refresh", "7", "id", 60L)).authVersion());
        }

        @Test @DisplayName("음수 인증 버전은 사용할 수 없다")
        void rejectsNegativeAuthVersion() {
            assertThrows(BadCredentialsException.class, () -> jwt.validateAccessToken(jwt.createAccessToken(7L, -1)));
            assertRefreshUnauthorized(jwt.createRefreshToken(7L, -1).token());
        }
    }

    @Nested
    @DisplayName("토큰 종류·서명·필수 값 검증")
    class Validation {

        @Test @DisplayName("리프레시 토큰을 액세스 토큰으로 쓸 수 없다")
        void refreshCannotBeAccess() {
            assertThrows(BadCredentialsException.class,
                    () -> jwt.validateAccessToken(jwt.createRefreshToken(7L, 0).token()));
        }

        @Test @DisplayName("액세스 토큰을 리프레시 토큰으로 쓸 수 없다")
        void accessCannotBeRefresh() { assertRefreshUnauthorized(jwt.createAccessToken(7L, 0)); }

        @Test @DisplayName("서명 키가 같아도 tokenType이 다르면 거절한다")
        void checksTypeIndependentlyOfSignature() {
            assertThrows(BadCredentialsException.class,
                    () -> jwt.validateAccessToken(signed(ACCESS, "refresh", "7", "id", 60L)));
            assertRefreshUnauthorized(signed(REFRESH, "access", "7", "id", 60L));
        }

        @Test @DisplayName("다른 키로 서명한 토큰을 거절한다")
        void rejectsWrongSignature() {
            assertThrows(BadCredentialsException.class,
                    () -> jwt.validateAccessToken(signed(REFRESH, "access", "7", "id", 60L)));
            assertRefreshUnauthorized(signed(ACCESS, "refresh", "7", "id", 60L));
        }

        @Test @DisplayName("만료된 액세스·리프레시 토큰을 거절한다")
        void rejectsExpired() {
            assertThrows(BadCredentialsException.class,
                    () -> jwt.validateAccessToken(signed(ACCESS, "access", "7", "id", -60L)));
            assertRefreshUnauthorized(signed(REFRESH, "refresh", "7", "id", -60L));
        }

        @Test @DisplayName("만료 시각이 없는 토큰을 거절한다")
        void requiresExpiration() {
            assertThrows(BadCredentialsException.class,
                    () -> jwt.validateAccessToken(signed(ACCESS, "access", "7", "id", null)));
            assertRefreshUnauthorized(signed(REFRESH, "refresh", "7", "id", null));
        }

        @Test @DisplayName("리프레시 토큰에 사용자 ID와 토큰 ID가 필요하다")
        void requiresRefreshClaims() {
            assertRefreshUnauthorized(signed(REFRESH, "refresh", null, "id", 60L));
            assertRefreshUnauthorized(signed(REFRESH, "refresh", "7", null, 60L));
            assertRefreshUnauthorized(signed(REFRESH, "refresh", "7", " ", 60L));
            assertRefreshUnauthorized(signed(REFRESH, "refresh", "invalid", "id", 60L));
        }

        @ParameterizedTest(name = "{index}. {0}")
        @MethodSource("com.ptssam.backendapi.global.security.JwtServiceTest#malformedTokenCases")
        @DisplayName("비어 있거나 깨진 토큰은 인증 실패다")
        void rejectsMalformed(String token) {
            assertThrows(BadCredentialsException.class, () -> jwt.validateAccessToken(token));
            assertRefreshUnauthorized(token);
        }
    }

    private void assertRefreshUnauthorized(String token) {
        var error = assertThrows(ResponseStatusException.class, () -> jwt.validateRefreshToken(token));
        assertEquals(401, error.getStatusCode().value());
    }

    private String signed(String key, String type, String subject, String id, Long lifetime) {
        var builder = Jwts.builder().subject(subject).id(id).claim("tokenType", type);
        if (lifetime != null) builder.expiration(Date.from(Instant.now().plusSeconds(lifetime)));
        return builder.signWith(Keys.hmacShaKeyFor(Decoders.BASE64.decode(key)), Jwts.SIG.HS256).compact();
    }
}
