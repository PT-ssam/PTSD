package com.ptssam.backendapi.global.security;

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
import java.util.UUID;

@Service
public class JwtService {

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


    public String createAccessToken(Long userId) {
        OffsetDateTime now = OffsetDateTime.now(ZoneOffset.UTC);

        return Jwts.builder()
                .subject(userId.toString())
                .claim("tokenType", "access")
                .issuedAt(Date.from(now.toInstant()))
                .expiration(Date.from(
                        now.plusSeconds(accessExpirationSeconds).toInstant()
                ))
                .signWith(accessKey, Jwts.SIG.HS256)
                .compact();
    }

    public RefreshToken createRefreshToken(Long userId) {
        OffsetDateTime now = OffsetDateTime.now(ZoneOffset.UTC)
                .truncatedTo(ChronoUnit.SECONDS);

        OffsetDateTime expiresAt = now.plusSeconds(refreshExpirationSeconds);
        String tokenId = UUID.randomUUID().toString();

        String token = Jwts.builder()
                .subject(userId.toString())
                .id(tokenId)
                .claim("tokenType", "refresh")
                .issuedAt(Date.from(now.toInstant()))
                .expiration(Date.from(expiresAt.toInstant()))
                .signWith(refreshKey, Jwts.SIG.HS256)
                .compact();

        return new RefreshToken(tokenId, token, expiresAt);
    }

    // access 토큰 검증
    public Long validateAccessToken(String token) {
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

            return userId;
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

            Long userId = Long.valueOf(claims.getSubject());

            return new RefreshClaims(userId, claims.getId());

        } catch (JwtException | IllegalArgumentException exception) {
            throw invalidRefreshToken();
        }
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

    public record RefreshClaims(Long userId, String tokenId) {
    }

}
