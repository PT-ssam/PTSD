package com.ptssam.backendapi.global.config;

import com.ptssam.backendapi.domain.sessions.websocket.SessionWebSocketHandler.SessionPrincipal;
import com.ptssam.backendapi.domain.sessions.service.DemoSessionService;
import com.ptssam.backendapi.domain.sessions.websocket.SessionWebSocketHandler;
import com.ptssam.backendapi.global.security.SecurityErrorResponse;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.Profile;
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
@Profile("ws-demo")
public class SessionWebSocketConfig {
    private static final String WS_PATH = "/ws/sessions/{sessionId}";
    private static final Pattern UUID_FORMAT = Pattern.compile(
            "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}");

    // GET요청은 여기서 받음(ws/sessions/{sessionId}?ticket=..)
    @Bean
    SimpleUrlHandlerMapping sessionWebSocketMapping(SessionWebSocketHandler handler) {
        return new SimpleUrlHandlerMapping(Map.of(WS_PATH, handler), -1);
    }

    // 웹소켓 전용 체인
    @Bean
    @Order(-1)
    SecurityWebFilterChain sessionWebSocketSecurity(
            ServerHttpSecurity http,
            DemoSessionService demoSessionService,
            SecurityErrorResponse securityErrorResponse,
            @Value("${app.ws.allowed-origin}") String allowedOrigin
    ) {
        var matcher = new PathPatternParserServerWebExchangeMatcher(WS_PATH, HttpMethod.GET);

        // 인증 정보를 HTTP 세션에 저장하지 않는다.
        // 검증에 성공한 인증 정보는 현재 요청에서 핸드셰이크로 전달
        var noSession = NoOpServerSecurityContextRepository.getInstance();

        // 타입을 먼저 지정해 AuthenticationWebFilter의 매니저 생성자를 선택한다.
        // 여기서 받는 authentication은 아래 Converter가 만든 미인증 객체다.
        ReactiveAuthenticationManager ticketAuthenticationManager = authentication -> {
            // 아직 검증 전이므로 principal에는 URL에서 받은 회차 ID가 들어 있다.
            String sessionId = (String) authentication.getPrincipal();
            String ticket = (String) authentication.getCredentials();

            // Redis에서 해당 회차의 티켓을 조회하면서 삭제함(빈값이면 인증실패임)
            return demoSessionService.consumeTicket(sessionId, ticket)
                    .switchIfEmpty(Mono.error(new BadCredentialsException("접속 티켓 오류")))
                    .map(userId -> UsernamePasswordAuthenticationToken.authenticated(
                            // 이제 principal은 핸들러가 신뢰할 수 있는 회차 ID와 사용자 ID다.
                            new SessionPrincipal(sessionId, userId),
                            null,       // 인증이 끝났으니 결과에 티켓 원문을 남기지 않는다.
                            List.of()   // 이 경로는 역할 검사 없이 인증 여부만 확인한다.
                    ));
        };

        var ticketFilter = new AuthenticationWebFilter(ticketAuthenticationManager);
        ticketFilter.setSecurityContextRepository(noSession);

        // Converter는 HTTP 요청에서 인증에 필요한 값만 꺼내 매니저에 전달한다.
        // UUID 형식 검사만 여기서 하고, 티켓이 유효한지는 매니저가 Redis에서 확인한다.
        ticketFilter.setServerAuthenticationConverter(exchange ->
                matcher.matches(exchange).flatMap(match -> {
                    String sessionId = (String) match.getVariables().get("sessionId");
                    String ticket = exchange.getRequest().getQueryParams().getFirst("ticket");

                    if (!isUuid(sessionId) || !isUuid(ticket)) {
                        return Mono.error(new BadCredentialsException("접속 티켓 오류"));
                    }

                    return Mono.just(
                            UsernamePasswordAuthenticationToken.unauthenticated(sessionId, ticket));
                }));

        // Converter나 매니저에서 인증 오류가 나면 업그레이드 전에 HTTP 401로 응답한다.
        ticketFilter.setAuthenticationFailureHandler((exchange, error) ->
                securityErrorResponse.write(exchange.getExchange(), HttpStatus.UNAUTHORIZED,
                        "접속 티켓이 없거나 유효하지 않습니다."));

        return http
                .securityMatcher(matcher)
                .httpBasic(ServerHttpSecurity.HttpBasicSpec::disable)
                .formLogin(ServerHttpSecurity.FormLoginSpec::disable)
                .securityContextRepository(noSession)
                .requestCache(cache -> cache.requestCache(NoOpServerRequestCache.getInstance()))
                .addFilterAt((exchange, chain) -> {
                    var headers = exchange.getRequest().getHeaders();

                    // 일반 GET이나 허용되지 않은 사이트의 요청이
                    // 일회용 티켓을 소모하지 않도록 Redis 조회 전에 검사한다.
                    if (!"websocket".equalsIgnoreCase(headers.getUpgrade())) {
                        return securityErrorResponse.write(exchange, HttpStatus.BAD_REQUEST,
                                "WebSocket 업그레이드가 필요합니다.");
                    }

                    if (!allowedOrigin.equals(headers.getOrigin())) {
                        return securityErrorResponse.write(exchange, HttpStatus.FORBIDDEN,
                                "허용되지 않은 접속 출처입니다.");
                    }

                    return ticketFilter.filter(exchange, chain);
                }, SecurityWebFiltersOrder.AUTHENTICATION)
                // anyExchange()의 범위는 위 securityMatcher에 걸린 요청뿐이다.
                .authorizeExchange(exchange -> exchange.anyExchange().authenticated())
                .build();
    }

    private static boolean isUuid(String value) {
        return value != null && UUID_FORMAT.matcher(value).matches();
    }
}
