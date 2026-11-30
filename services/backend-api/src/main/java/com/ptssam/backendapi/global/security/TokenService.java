package com.ptssam.backendapi.global.security;


import com.ptssam.backendapi.domain.user.entity.User;
import com.ptssam.backendapi.domain.user.repository.UserRepository;
import lombok.RequiredArgsConstructor;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Mono;
import reactor.core.scheduler.Schedulers;

import java.time.OffsetDateTime;

@Service
@RequiredArgsConstructor
public class TokenService {

    private final JwtService jwtService;
    private final RefreshTokenStore refreshTokenStore;
    private final UserRepository userRepository;

    // 로그인 후 토큰 전달
    public Mono<TokenPair> issueTokens(User user) {
        // 로그인 시 비밀번호를 검증한 회원 정보에서 버전을 그대로 가져온다.
        return generateTokens(user.getId(), user.getAuthVersion())
                .flatMap(tokens -> refreshTokenStore.save(
                                tokens.refreshToken().tokenId(),
                                user.getId(),
                                tokens.refreshToken().expiresAt()
                        )
                        .thenReturn(tokens.toTokenPair()));
    }

    // 리프레시 토큰 검증 후 교체
    public Mono<TokenPair> refreshTokens(String refreshToken) {
        return Mono.defer(() -> {
            // 서명·만료시각·토큰 종류 검증
            JwtService.RefreshClaims claims =
                    jwtService.validateRefreshToken(refreshToken);

            return userRepository.findById(claims.userId())
                    .filter(user -> user.getDeletedAt() == null)
                    .filter(user -> user.getAuthVersion() == claims.authVersion())
                    .switchIfEmpty(Mono.error(invalidRefreshToken()))
                    .flatMap(user -> generateTokens(user.getId(), claims.authVersion())
                            .flatMap(tokens -> refreshTokenStore.rotate(
                                        claims.tokenId(),
                                        tokens.refreshToken().tokenId(),
                                        user.getId(),
                                        tokens.refreshToken().expiresAt()
                                )
                                .flatMap(rotated -> {
                                    if (!rotated) {
                                        return Mono.error(
                                                invalidRefreshToken()
                                        );
                                    }

                                    return Mono.just(tokens.toTokenPair());
                                })));
        });
    }

    private Mono<GeneratedTokens> generateTokens(Long userId, int authVersion) {
        // JTI 난수 생성과 JWT 생성을 이벤트 루프 밖에서 실행한다.
        // DB 조회 뒤 콜백에서 호출돼도 이 블록 자체가 boundedElastic에서 실행된다.
        return Mono.fromCallable(() -> new GeneratedTokens(
                        jwtService.createAccessToken(userId, authVersion),
                        jwtService.createRefreshToken(userId, authVersion)
                ))
                .subscribeOn(Schedulers.boundedElastic());
    }

    private record GeneratedTokens(String accessToken, JwtService.RefreshToken refreshToken) {
        TokenPair toTokenPair() {
            return new TokenPair(accessToken, refreshToken.token(), refreshToken.expiresAt());
        }
    }

    // 로그아웃시 redis에서 리프레시 토큰 삭제
    public Mono<Void> logout(String refreshToken) {
        if (refreshToken == null || refreshToken.isBlank()) {
            return Mono.empty();
        }

        return Mono.defer(() -> {
                    JwtService.RefreshClaims claims =
                            jwtService.validateRefreshToken(refreshToken);

                    return refreshTokenStore.delete(
                            claims.tokenId(),
                            claims.userId()
                    );
                })
                .onErrorResume(
                        ResponseStatusException.class,
                        exception -> Mono.empty()
                );
    }

    private ResponseStatusException invalidRefreshToken() {
        return new ResponseStatusException(
                HttpStatus.UNAUTHORIZED,
                "유효하지 않거나 만료된 리프레시 토큰입니다."
        );
    }

    public record TokenPair(
            String accessToken,
            String refreshToken,
            OffsetDateTime refreshExpiresAt
    ) {
    }
}
