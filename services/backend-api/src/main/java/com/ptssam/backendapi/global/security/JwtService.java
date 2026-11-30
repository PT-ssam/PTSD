package com.ptssam.backendapi.global.security;

import com.ptssam.backendapi.global.util.UuidGenerator;
import io.jsonwebtoken.Claims;
import io.jsonwebtoken.JwtException;
import io.jsonwebtoken.JwtParser;
import io.jsonwebtoken.Jwts;
import io.jsonwebtoken.io.Decoders;
import io.jsonwebtoken.security.Keys;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.security.authentication.BadCredentialsException;
import org.springframework.stereotype.Service;
import org.springframework.web.server.ResponseStatusException;

import javax.crypto.SecretKey;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.time.temporal.ChronoUnit;
import java.util.Date;

@Service
public class JwtService {

    private static final String AUTH_VERSION = "authVersion";

    private final SecretKey accessKey;
    private final SecretKey refreshKey;

    private final long accessExpirationSeconds;
    private final long refreshExpirationSeconds;

    private final JwtParser accessParser;
    private final JwtParser refreshParser;



    public JwtService(
            @Value("${app.jwt.secret}") String accessSecret,
            @Value("${app.jwt.refresh-secret}") String refreshSecret,
            @Value("${app.jwt.access-expiration-seconds}") long accessExpirationSeconds,
            @Value("${app.jwt.refresh-expiration-seconds}") long refreshExpirationSeconds
    ) {
        this.accessKey = Keys.hmacShaKeyFor(Decoders.BASE64.decode(accessSecret));
        this.refreshKey = Keys.hmacShaKeyFor(Decoders.BASE64.decode(refreshSecret));
        this.accessExpirationSeconds = accessExpirationSeconds;
        this.refreshExpirationSeconds = refreshExpirationSeconds;
        this.accessParser = Jwts.parser()
                .verifyWith(accessKey)
                .require("tokenType", "access")
                .build();

        this.refreshParser = Jwts.parser()
                .verifyWith(refreshKey)
                .require("tokenType", "refresh")
                .build();
    }


    public String createAccessToken(Long userId, int authVersion) {
        OffsetDateTime now = OffsetDateTime.now(ZoneOffset.UTC);

        return Jwts.builder()
                .subject(userId.toString())
                .claim("tokenType", "access")
                .claim(AUTH_VERSION, authVersion)
                .issuedAt(Date.from(now.toInstant()))
                .expiration(Date.from(
                        now.plusSeconds(accessExpirationSeconds).toInstant()
                ))
                .signWith(accessKey, Jwts.SIG.HS256)
                .compact();
    }

    public RefreshToken createRefreshToken(Long userId, int authVersion) {
        OffsetDateTime now = OffsetDateTime.now(ZoneOffset.UTC)
                .truncatedTo(ChronoUnit.SECONDS);

        OffsetDateTime expiresAt = now.plusSeconds(refreshExpirationSeconds);
        String tokenId = UuidGenerator.newString();

        String token = Jwts.builder()
                .subject(userId.toString())
                .id(tokenId)
                .claim("tokenType", "refresh")
                .claim(AUTH_VERSION, authVersion)
                .issuedAt(Date.from(now.toInstant()))
                .expiration(Date.from(expiresAt.toInstant()))
                .signWith(refreshKey, Jwts.SIG.HS256)
                .compact();

        return new RefreshToken(tokenId, token, expiresAt);
    }

    // access 토큰 검증
    public AccessClaims validateAccessToken(String token) {
        try {
            Claims claims = accessParser
                    .parseSignedClaims(token)
                    .getPayload();

            if (claims.getExpiration() == null || claims.getSubject() == null) {
                throw new BadCredentialsException("유효하지 않은 액세스 토큰입니다.");
            }

            long userId = Long.parseLong(claims.getSubject());

            if (userId <= 0) {
                throw new BadCredentialsException("유효하지 않은 액세스 토큰입니다.");
            }

            return new AccessClaims(userId, readAuthVersion(claims), claims.getExpiration().toInstant());
        } catch (JwtException | IllegalArgumentException exception) {
            throw new BadCredentialsException(
                    "유효하지 않거나 만료된 액세스 토큰입니다.",
                    exception
            );
        }
    }

    // refresh토큰 검증
    public RefreshClaims validateRefreshToken(String token) {
        try {
            Claims claims = refreshParser
                    .parseSignedClaims(token)
                    .getPayload();

            if (claims.getExpiration() == null
                    || claims.getSubject() == null
                    || claims.getId() == null
                    || claims.getId().isBlank()) {
                throw invalidRefreshToken();
            }

            long userId = Long.parseLong(claims.getSubject());
            if (userId <= 0) {
                throw invalidRefreshToken();
            }

            return new RefreshClaims(userId, claims.getId(), readAuthVersion(claims));

        } catch (JwtException | IllegalArgumentException exception) {
            throw invalidRefreshToken();
        }
    }

    private static int readAuthVersion(Claims claims) {
        Integer version = claims.get(AUTH_VERSION, Integer.class);
        if (version != null && version < 0) {
            throw new IllegalArgumentException("인증 버전은 음수일 수 없습니다.");
        }
        // 배포 전 발급된 토큰은 회원의 인증 버전이 0일 때만 사용할 수 있다.
        return version == null ? 0 : version;
    }

    public long getRefreshExpirationSeconds() {
        return refreshExpirationSeconds;
    }

    private ResponseStatusException invalidRefreshToken() {
        return new ResponseStatusException(
                HttpStatus.UNAUTHORIZED,
                "유효하지 않거나 만료된 리프레시 토큰입니다."
        );
    }

    // 서버 내부에서만 사용. API 응답에 그대로 반환하지 않는다.
    public record RefreshToken(String tokenId, String token, OffsetDateTime expiresAt) {
    }

    public record AccessClaims(long userId, int authVersion, java.time.Instant expiresAt) {
    }

    public record RefreshClaims(long userId, String tokenId, int authVersion) {
    }

}
