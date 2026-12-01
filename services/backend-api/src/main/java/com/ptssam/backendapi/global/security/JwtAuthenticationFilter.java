package com.ptssam.backendapi.global.security;

import com.ptssam.backendapi.global.security.SecurityFailureLog.Reason;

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

            // 화면 접속 비밀번호(Ingress basic auth)를 통과하면 브라우저가 Basic 헤더를 자동으로 붙인다.
            // 이 헤더는 Ingress 용이므로 토큰이 없는 요청처럼 처리한다 (보호된 API 는 그대로 401).
            if (authorization.regionMatches(true, 0, "Basic ", 0, 6)) {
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
                        "유효하지 않거나 만료된 액세스 토큰입니다.", Reason.INVALID_ACCESS_TOKEN
                )
        );
    }

    private static ReactiveAuthenticationManager authenticationManager(
            JwtService jwtService,
            UserRepository userRepository
    ) {
        // 활성 계정의 현재 버전과 역할을 확인하고, 검증한 토큰 버전을 후속 작업에 전달한다.
        return authentication -> Mono.fromCallable(() -> jwtService.validateAccessToken(
                        (String) authentication.getCredentials()))
                .flatMap(claims -> userRepository.findActiveRoleByIdAndAuthVersion(claims.userId(), claims.authVersion())
                        .switchIfEmpty(Mono.error(new BadCredentialsException("유효하지 않은 계정 인증입니다.")))
                        .map(UserRole::valueOf)
                        .map(role -> {
                            var authenticated = UsernamePasswordAuthenticationToken.authenticated(
                                    claims.userId(), null, List.of(new SimpleGrantedAuthority("ROLE_" + role.name())));
                            authenticated.setDetails(claims);
                            return authenticated;
                        }));
    }
}
