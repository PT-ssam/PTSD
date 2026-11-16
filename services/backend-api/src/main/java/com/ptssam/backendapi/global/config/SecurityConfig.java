package com.ptssam.backendapi.global.config;

import com.ptssam.backendapi.global.security.SecurityFailureLog.Reason;

import com.ptssam.backendapi.domain.user.entity.UserRole;
import com.ptssam.backendapi.domain.user.repository.UserRepository;
import com.ptssam.backendapi.global.security.JwtAuthenticationFilter;
import com.ptssam.backendapi.global.security.JwtService;
import com.ptssam.backendapi.global.security.SecurityErrorResponse;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.http.HttpMethod;
import org.springframework.http.HttpStatus;
import org.springframework.security.config.annotation.web.reactive.EnableWebFluxSecurity;
import org.springframework.security.config.web.server.SecurityWebFiltersOrder;
import org.springframework.security.config.web.server.ServerHttpSecurity;
import org.springframework.security.crypto.bcrypt.BCryptPasswordEncoder;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.security.web.server.SecurityWebFilterChain;
import org.springframework.security.web.server.context.NoOpServerSecurityContextRepository;
import org.springframework.security.web.server.csrf.CookieServerCsrfTokenRepository;
import org.springframework.security.web.server.savedrequest.NoOpServerRequestCache;

@Configuration
@EnableWebFluxSecurity
public class SecurityConfig {

    @Bean
    public PasswordEncoder passwordEncoder(){
        return new BCryptPasswordEncoder();
    }


    @Bean
    public SecurityWebFilterChain securityWebFilterChain(
            ServerHttpSecurity http,
            JwtService jwtService,
            UserRepository userRepository,
            SecurityErrorResponse securityErrorResponse,
            @Value("${app.cookie.secure}") boolean secureCookie
    ) {
        CookieServerCsrfTokenRepository csrfRepository =
                new CookieServerCsrfTokenRepository();

        csrfRepository.setCookieCustomizer(cookie -> cookie
                .path("/")
                .httpOnly(true)
                .secure(secureCookie)
                .sameSite("Lax")
        );

        return http
                .httpBasic(ServerHttpSecurity.HttpBasicSpec::disable)
                .formLogin(ServerHttpSecurity.FormLoginSpec::disable)
                .logout(ServerHttpSecurity.LogoutSpec::disable)
                .securityContextRepository(
                        NoOpServerSecurityContextRepository.getInstance()
                )
                .requestCache(cache -> cache.requestCache(
                        NoOpServerRequestCache.getInstance()
                ))
                .csrf(csrf -> csrf
                        .csrfTokenRepository(csrfRepository)
                        .accessDeniedHandler((exchange, exception) ->
                                securityErrorResponse.write(
                                        exchange,
                                        HttpStatus.FORBIDDEN,
                                        "CSRF 토큰이 없거나 유효하지 않습니다.", Reason.INVALID_CSRF_TOKEN
                                )
                        )
                )
                .exceptionHandling(exceptions -> exceptions
                        .authenticationEntryPoint((exchange, exception) ->
                                securityErrorResponse.write(
                                        exchange,
                                        HttpStatus.UNAUTHORIZED,
                                        "인증이 필요합니다.", Reason.AUTHENTICATION_REQUIRED
                                )
                        )
                        .accessDeniedHandler((exchange, exception) ->
                                securityErrorResponse.write(
                                        exchange,
                                        HttpStatus.FORBIDDEN,
                                        "접근 권한이 없습니다.", Reason.ACCESS_DENIED
                                )
                        )
                )
                .addFilterAt(
                        new JwtAuthenticationFilter(
                                jwtService,
                                userRepository,
                                securityErrorResponse
                        ),
                        SecurityWebFiltersOrder.AUTHENTICATION
                )
                .authorizeExchange(exchange -> exchange
                        .pathMatchers(HttpMethod.GET, "/user/csrf").permitAll()
                        .pathMatchers(
                                HttpMethod.POST,
                                "/user/signup",
                                "/user/login",
                                "/user/refresh",
                                "/user/logout"
                        ).permitAll()
                        .pathMatchers("/admin", "/admin/**").hasRole(UserRole.ADMIN.name())
                        .anyExchange().authenticated()
                )
                .build();
    }
}
