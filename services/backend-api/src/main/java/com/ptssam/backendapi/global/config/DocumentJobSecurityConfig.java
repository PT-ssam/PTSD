package com.ptssam.backendapi.global.config;

import com.ptssam.backendapi.global.security.SecurityFailureLog.Reason;

import com.ptssam.backendapi.global.security.SecurityErrorResponse;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.core.annotation.Order;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpMethod;
import org.springframework.http.HttpStatus;
import org.springframework.security.authentication.BadCredentialsException;
import org.springframework.security.authentication.ReactiveAuthenticationManager;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.config.web.server.SecurityWebFiltersOrder;
import org.springframework.security.config.web.server.ServerHttpSecurity;
import org.springframework.security.core.authority.SimpleGrantedAuthority;
import org.springframework.security.web.server.SecurityWebFilterChain;
import org.springframework.security.web.server.authentication.AuthenticationWebFilter;
import org.springframework.security.web.server.context.NoOpServerSecurityContextRepository;
import org.springframework.security.web.server.savedrequest.NoOpServerRequestCache;
import org.springframework.security.web.server.util.matcher.ServerWebExchangeMatchers;
import reactor.core.publisher.Mono;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.List;

@Configuration(proxyBeanMethods = false)
public class DocumentJobSecurityConfig {

    private static final String WORKER = "document-worker";
    private static final String SERVICE_AUTHORITY = "AI_INTERNAL";
    private static final String BEARER = "Bearer ";
    private static final String AUTH_ERROR = "유효한 문서 처리 서비스 토큰이 필요합니다.";

    // 워커 결과 통지와 AI의 질문·문서 근거 조회에 서비스 토큰을 적용한다.
    @Bean
    @Order(-2)
    SecurityWebFilterChain documentJobResultSecurity(ServerHttpSecurity http, SecurityErrorResponse errorResponse,
                                                     @Value("${app.document-jobs.callback-token}") String token) {
        var resultMatcher = ServerWebExchangeMatchers.pathMatchers(HttpMethod.POST,
                "/internal/project/{projectId}/personas/initial",
                "/internal/project/{projectId}/chunks/search",
                "/internal/sessions/{sessionId}/questions",
                "/internal/document-jobs/{jobId}/result",
                "/internal/file-parsing-jobs/{jobId}/result",
                "/internal/file-embedding-jobs/{jobId}/result",
                "/internal/persona-generation-jobs/{jobId}/result",
                "/internal/persona-generation-jobs/{jobId}/field-data/search",
                "/internal/evaluation-jobs/{jobId}/result");
        String questionsPath = "/internal/sessions/{sessionId}/questions";
        String fieldDataPath = "/internal/sessions/{sessionId}/field-data";
        String selectedFieldDataPath = "/internal/persona-generation-jobs/{jobId}/field-data";
        // AI 작업 상태 저장소(PTSD-254): 모든 메서드에 서비스 토큰을 요구한다.
        String aiStatesPath = "/internal/ai-states/**";
        var matcher = ServerWebExchangeMatchers.matchers(
                resultMatcher,
                ServerWebExchangeMatchers.pathMatchers(HttpMethod.GET, questionsPath, fieldDataPath, selectedFieldDataPath),
                ServerWebExchangeMatchers.pathMatchers(HttpMethod.HEAD, questionsPath, fieldDataPath, selectedFieldDataPath),
                ServerWebExchangeMatchers.pathMatchers(aiStatesPath));
        var noSession = NoOpServerSecurityContextRepository.getInstance();
        byte[] expected = token.getBytes(StandardCharsets.UTF_8);
        ReactiveAuthenticationManager authenticate = request -> {
            String supplied = (String) request.getCredentials();
            if (token.isBlank() || !MessageDigest.isEqual(expected, supplied.getBytes(StandardCharsets.UTF_8))) {
                return Mono.error(new BadCredentialsException(AUTH_ERROR));
            }
            return Mono.just(UsernamePasswordAuthenticationToken.authenticated(
                    WORKER, null, List.of(new SimpleGrantedAuthority(SERVICE_AUTHORITY))));
        };

        var filter = new AuthenticationWebFilter(authenticate);
        filter.setSecurityContextRepository(noSession);
        filter.setServerAuthenticationConverter(exchange -> {
            String header = exchange.getRequest().getHeaders().getFirst(HttpHeaders.AUTHORIZATION);
            if (header == null || !header.regionMatches(true, 0, BEARER, 0, BEARER.length())) {
                return Mono.empty();
            }
            return Mono.just(UsernamePasswordAuthenticationToken.unauthenticated(WORKER, header.substring(BEARER.length())));
        });
        filter.setAuthenticationFailureHandler((exchange, error) ->
                errorResponse.write(exchange.getExchange(), HttpStatus.UNAUTHORIZED, AUTH_ERROR, Reason.INVALID_SERVICE_TOKEN));

        return http.securityMatcher(matcher)
                .httpBasic(ServerHttpSecurity.HttpBasicSpec::disable)
                .formLogin(ServerHttpSecurity.FormLoginSpec::disable)
                .logout(ServerHttpSecurity.LogoutSpec::disable)
                .csrf(ServerHttpSecurity.CsrfSpec::disable)
                .securityContextRepository(noSession)
                .requestCache(cache -> cache.requestCache(NoOpServerRequestCache.getInstance()))
                .exceptionHandling(spec -> spec.authenticationEntryPoint((exchange, error) ->
                        errorResponse.write(exchange, HttpStatus.UNAUTHORIZED, AUTH_ERROR, Reason.INVALID_SERVICE_TOKEN)))
                .addFilterAt(filter, SecurityWebFiltersOrder.AUTHENTICATION)
                .authorizeExchange(spec -> spec.anyExchange().hasAuthority(SERVICE_AUTHORITY))
                .build();
    }
}
