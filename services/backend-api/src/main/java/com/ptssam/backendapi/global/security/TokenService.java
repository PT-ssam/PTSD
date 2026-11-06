package com.ptssam.backendapi.global.security;


import com.ptssam.backendapi.domain.user.entity.User;
import com.ptssam.backendapi.domain.user.repository.UserRepository;
import lombok.RequiredArgsConstructor;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Mono;

import java.time.OffsetDateTime;

@Service
@RequiredArgsConstructor
public class TokenService {

    private final JwtService jwtService;
    private final RefreshTokenStore refreshTokenStore;
    private final UserRepository userRepository;

    // 로그인 후 토큰 전달
    public Mono<TokenPair> issueTokens(User user) {
        return Mono.defer(() -> {
            Long userId = user.getId();

            String accessToken = jwtService.createAccessToken(userId);
            JwtService.RefreshToken refreshToken =
                    jwtService.createRefreshToken(userId);

            return refreshTokenStore.save(
                            refreshToken.tokenId(),
                            userId,
                            refreshToken.expiresAt()
                    )
                    .thenReturn(new TokenPair(
                            accessToken,
                            refreshToken.token(),
                            refreshToken.expiresAt()
                    ));
        });
    }

    // 리프레시 토큰 검증 후 교체
    public Mono<TokenPair> refreshTokens(String refreshToken) {
        return Mono.defer(() -> {
            // 서명·만료시각·토큰 종류 검증
            JwtService.RefreshClaims claims =
                    jwtService.validateRefreshToken(refreshToken);

            return userRepository.findById(claims.userId())
                    .filter(user -> user.getDeletedAt() == null)
                    .switchIfEmpty(Mono.error(invalidRefreshToken()))
                    .flatMap(user -> {
                        String newAccessToken =
                                jwtService.createAccessToken(user.getId());

                        JwtService.RefreshToken newRefreshToken =
                                jwtService.createRefreshToken(user.getId());

                        return refreshTokenStore.rotate(
                                        claims.tokenId(),
                                        newRefreshToken.tokenId(),
                                        user.getId(),
                                        newRefreshToken.expiresAt()
                                )
                                .flatMap(rotated -> {
                                    if (!rotated) {
                                        return Mono.error(
                                                invalidRefreshToken()
                                        );
                                    }

                                    return Mono.just(new TokenPair(
                                            newAccessToken,
                                            newRefreshToken.token(),
                                            newRefreshToken.expiresAt()
                                    ));
                                });
                    });
        });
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
