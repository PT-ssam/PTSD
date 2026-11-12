package com.ptssam.backendapi.global.security;

import com.ptssam.backendapi.domain.user.entity.UserRole;
import com.ptssam.backendapi.domain.user.repository.UserRepository;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.security.authentication.BadCredentialsException;
import org.springframework.security.authentication.ReactiveAuthenticationManager;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.core.authority.SimpleGrantedAuthority;
import org.springframework.security.web.server.authentication.AuthenticationWebFilter;
import reactor.core.publisher.Mono;

import java.util.List;

// 토큰 추출, 인증, 실패처리를 모으기 위해 상속받아서 사용
public class JwtAuthenticationFilter extends AuthenticationWebFilter {


    public JwtAuthenticationFilter(
            JwtService jwtService,
            UserRepository userRepository,
            SecurityErrorResponse securityErrorResponse
    ) {
        super(authenticationManager(jwtService, userRepository));

        setServerAuthenticationConverter(exchange -> {
            String authorization = exchange.getRequest()
                    .getHeaders()
                    .getFirst(HttpHeaders.AUTHORIZATION);

            if (authorization == null) {
                return Mono.empty();
            }

            if (!authorization.regionMatches(true, 0, "Bearer ", 0, 7)) {
                return Mono.error(
                        new BadCredentialsException("Bearer 인증이 필요합니다.")
                );
            }

            String token = authorization.substring(7).trim();

            if (token.isEmpty()) {
                return Mono.error(
                        new BadCredentialsException("액세스 토큰이 없습니다.")
                );
            }

            return Mono.just(
                    UsernamePasswordAuthenticationToken.unauthenticated(
                            "access-token",
                            token
                    )
            );
        });

        setAuthenticationFailureHandler((webFilterExchange, exception) ->
                securityErrorResponse.write(
                        webFilterExchange.getExchange(),
                        HttpStatus.UNAUTHORIZED,
                        "유효하지 않거나 만료된 액세스 토큰입니다."
                )
        );
    }

    private static ReactiveAuthenticationManager authenticationManager(
            JwtService jwtService,
            UserRepository userRepository
    ) {
        // 발급된 토큰으로도 계정 상태와 역할 변경을 다음 요청에서 바로 반영한다.
        return authentication -> Mono.fromCallable(() -> jwtService.validateAccessToken(
                        (String) authentication.getCredentials()))
                .flatMap(userId -> userRepository.findActiveRoleById(userId)
                        .switchIfEmpty(Mono.error(new BadCredentialsException("활성 계정을 찾을 수 없습니다.")))
                        .map(UserRole::valueOf)
                        .map(role -> UsernamePasswordAuthenticationToken.authenticated(
                                userId, null, List.of(new SimpleGrantedAuthority("ROLE_" + role.name())))));
    }
}
