package com.ptssam.backendapi.global.config;

import com.ptssam.backendapi.global.security.SecurityFailureLog.Reason;

import com.ptssam.backendapi.domain.sessions.service.SessionService;
import com.ptssam.backendapi.domain.sessions.websocket.SessionWebSocketHandler;
import com.ptssam.backendapi.domain.sessions.websocket.SessionWebSocketHandler.SessionPrincipal;
import com.ptssam.backendapi.global.security.SecurityErrorResponse;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.core.annotation.Order;
import org.springframework.http.HttpMethod;
import org.springframework.http.HttpStatus;
import org.springframework.security.authentication.BadCredentialsException;
import org.springframework.security.authentication.ReactiveAuthenticationManager;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.config.web.server.SecurityWebFiltersOrder;
import org.springframework.security.config.web.server.ServerHttpSecurity;
import org.springframework.security.web.server.SecurityWebFilterChain;
import org.springframework.security.web.server.authentication.AuthenticationWebFilter;
import org.springframework.security.web.server.context.NoOpServerSecurityContextRepository;
import org.springframework.security.web.server.savedrequest.NoOpServerRequestCache;
import org.springframework.security.web.server.util.matcher.PathPatternParserServerWebExchangeMatcher;
import org.springframework.web.reactive.handler.SimpleUrlHandlerMapping;
import reactor.core.publisher.Mono;

import java.util.List;
import java.util.Map;
import java.util.regex.Pattern;

@Configuration(proxyBeanMethods = false)
public class SessionWebSocketConfig {
    private static final String WS_PATH = "/ws/sessions/{sessionId}";
    private static final Pattern UUID_FORMAT = Pattern.compile(
            "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}");

    // /api 접두사는 WebFlux 설정에서 붙고, 이 매핑은 WebSocket 업그레이드를 받는다.
    @Bean
    SimpleUrlHandlerMapping sessionWebSocketMapping(SessionWebSocketHandler handler) {
        return new SimpleUrlHandlerMapping(Map.of(WS_PATH, handler), -1);
    }

    @Bean
    @Order(-1)
    SecurityWebFilterChain sessionWebSocketSecurity(
            ServerHttpSecurity http,
            SessionService sessionService,
            SecurityErrorResponse securityErrorResponse,
            @Value("${app.ws.allowed-origin}") String allowedOrigin
    ) {
        var matcher = new PathPatternParserServerWebExchangeMatcher(WS_PATH, HttpMethod.GET);

        // 인증 정보는 현재 핸드셰이크에만 전달한다.
        var noSession = NoOpServerSecurityContextRepository.getInstance();

        ReactiveAuthenticationManager ticketAuthenticationManager = authentication -> {
            long sessionId = (Long) authentication.getPrincipal();
            String ticket = (String) authentication.getCredentials();

            return sessionService.consumeTicket(sessionId, ticket)
                    .switchIfEmpty(Mono.error(new BadCredentialsException("접속 티켓 오류")))
                    .map(owner -> UsernamePasswordAuthenticationToken.authenticated(
                            new SessionPrincipal(sessionId, owner.userId(), owner.authVersion()), null, List.of()));
        };

        var ticketFilter = new AuthenticationWebFilter(ticketAuthenticationManager);
        ticketFilter.setSecurityContextRepository(noSession);

        // 경로에서는 숫자 세션 ID를 받고, 쿼리에서는 UUID 티켓을 받는다.
        ticketFilter.setServerAuthenticationConverter(exchange ->
                matcher.matches(exchange).flatMap(match -> {
                    String ticket = exchange.getRequest().getQueryParams().getFirst("ticket");
                    long sessionId;
                    try {
                        sessionId = Long.parseLong(match.getVariables().get("sessionId").toString());
                    } catch (NumberFormatException error) {
                        return Mono.error(new BadCredentialsException("접속 티켓 오류"));
                    }
                    if (sessionId <= 0 || ticket == null || !UUID_FORMAT.matcher(ticket).matches()) {
                        return Mono.error(new BadCredentialsException("접속 티켓 오류"));
                    }

                    return Mono.just(
                            UsernamePasswordAuthenticationToken.unauthenticated(sessionId, ticket));
                }));

        // Converter나 매니저에서 인증 오류가 나면 업그레이드 전에 HTTP 401로 응답한다.
        ticketFilter.setAuthenticationFailureHandler((exchange, error) ->
                securityErrorResponse.write(exchange.getExchange(), HttpStatus.UNAUTHORIZED,
                        "접속 티켓이 없거나 유효하지 않습니다.", Reason.INVALID_WS_TICKET));

        return http
                .securityMatcher(matcher)
                .httpBasic(ServerHttpSecurity.HttpBasicSpec::disable)
                .formLogin(ServerHttpSecurity.FormLoginSpec::disable)
                .securityContextRepository(noSession)
                .requestCache(cache -> cache.requestCache(NoOpServerRequestCache.getInstance()))
                .addFilterAt((exchange, chain) -> {
                    var headers = exchange.getRequest().getHeaders();

                    // 일반 GET이나 허용되지 않은 사이트의 요청에는 티켓을 소비하지 않는다.
                    if (!"websocket".equalsIgnoreCase(headers.getUpgrade())) {
                        return securityErrorResponse.write(exchange, HttpStatus.BAD_REQUEST,
                                "WebSocket 업그레이드가 필요합니다.", Reason.WS_UPGRADE_REQUIRED);
                    }

                    if (!allowedOrigin.equals(headers.getOrigin())) {
                        return securityErrorResponse.write(exchange, HttpStatus.FORBIDDEN,
                                "허용되지 않은 접속 출처입니다.", Reason.INVALID_WS_ORIGIN);
                    }

                    return ticketFilter.filter(exchange, chain);
                }, SecurityWebFiltersOrder.AUTHENTICATION)
                .authorizeExchange(exchange -> exchange.anyExchange().authenticated())
                .build();
    }
}
