package com.ptssam.backendapi.domain.user.controller;


import com.ptssam.backendapi.domain.user.dto.ChangePasswordRequest;
import com.ptssam.backendapi.domain.user.dto.LoginRequest;
import com.ptssam.backendapi.domain.user.dto.LoginResponse;
import com.ptssam.backendapi.domain.user.dto.SignUpRequest;
import com.ptssam.backendapi.domain.user.dto.SignUpResponse;
import com.ptssam.backendapi.domain.user.dto.UpdateUserNameRequest;
import com.ptssam.backendapi.domain.user.dto.UserProfileResponse;
import com.ptssam.backendapi.domain.user.dto.WithdrawAccountRequest;
import com.ptssam.backendapi.domain.user.service.AccountWithdrawalService;
import com.ptssam.backendapi.domain.user.service.PasswordChangeService;
import com.ptssam.backendapi.domain.user.service.UserService;
import com.ptssam.backendapi.global.response.ApiResponse;
import com.ptssam.backendapi.global.security.JwtService;
import com.ptssam.backendapi.global.security.TokenService;
import jakarta.validation.Valid;
import lombok.RequiredArgsConstructor;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseCookie;
import org.springframework.http.ResponseEntity;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.security.core.annotation.CurrentSecurityContext;
import org.springframework.security.web.server.csrf.CsrfToken;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.server.ResponseStatusException;
import org.springframework.web.server.ServerWebExchange;
import reactor.core.publisher.Mono;
import reactor.core.scheduler.Schedulers;

import java.time.Duration;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.util.Map;

@RestController
@RequestMapping("/user")
public class UserController {

    private static final String REFRESH_COOKIE_NAME = "refreshToken";
    private static final String REFRESH_COOKIE_PATH = "/api/user";

    private final UserService userService;
    private final AccountWithdrawalService accountWithdrawalService;
    private final PasswordChangeService passwordChangeService;
    private final TokenService tokenService;
    private final boolean secureCookie;
    private final boolean signupEnabled;

    public UserController(
            UserService userService,
            AccountWithdrawalService accountWithdrawalService,
            PasswordChangeService passwordChangeService,
            TokenService tokenService,
            @Value("${app.cookie.secure}") boolean secureCookie,
            @Value("${app.auth.signup-enabled:false}") boolean signupEnabled
    ) {
        this.userService = userService;
        this.accountWithdrawalService = accountWithdrawalService;
        this.passwordChangeService = passwordChangeService;
        this.tokenService = tokenService;
        this.secureCookie = secureCookie;
        this.signupEnabled = signupEnabled;
    }



    @PostMapping("/signup")
    public Mono<ResponseEntity<ApiResponse<SignUpResponse>>> signUp(
            @Valid @RequestBody SignUpRequest request
            ){
        if (!signupEnabled) {
            return Mono.error(new ResponseStatusException(HttpStatus.FORBIDDEN, "현재 회원가입이 일시 중단되었습니다."));
        }
        return userService.signUp(request)
                .map(response -> ApiResponse.respond(HttpStatus.CREATED, "회원가입이 완료됐습니다.", response));
    }

    // JWT에서 받은 사용자 ID로 내 정보를 조회한다.
    @GetMapping("/me")
    public Mono<ResponseEntity<ApiResponse<UserProfileResponse>>> getMe(
            @AuthenticationPrincipal Long userId) {
        return userService.getProfile(userId)
                .map(profile -> ApiResponse.respond(HttpStatus.OK, "내 정보를 조회했습니다.", profile));
    }

    // 로그인한 사용자의 이름을 수정한다.
    @PatchMapping("/me")
    public Mono<ResponseEntity<ApiResponse<UserProfileResponse>>> updateMe(
            @AuthenticationPrincipal Long userId,
            @Valid @RequestBody UpdateUserNameRequest request
    ) {
        return userService.updateName(userId, request.name())
                .map(profile -> ApiResponse.respond(HttpStatus.OK, "이름을 수정했습니다.", profile));
    }

    // 비밀번호 변경이 완료되면 현재 브라우저의 리프레시 쿠키를 만료시킨다.
    @PatchMapping("/me/password")
    public Mono<ResponseEntity<Void>> changePassword(
            @CurrentSecurityContext(expression = "authentication.details") JwtService.AccessClaims claims,
            @Valid @RequestBody ChangePasswordRequest request
    ) {
        return passwordChangeService.changePassword(claims.userId(), claims.authVersion(), request)
                .then(Mono.fromSupplier(() -> ResponseEntity.noContent()
                        .header(HttpHeaders.SET_COOKIE, clearRefreshCookie().toString())
                        .build()));
    }

    // 본인 탈퇴가 저장되면 현재 브라우저의 리프레시 쿠키를 만료시킨다.
    @DeleteMapping("/me")
    public Mono<ResponseEntity<Void>> withdrawMe(
            @AuthenticationPrincipal Long userId,
            @Valid @RequestBody WithdrawAccountRequest request
    ) {
        return accountWithdrawalService.withdraw(userId, request.currentPassword())
                .then(Mono.fromSupplier(() -> ResponseEntity.noContent()
                        .header(HttpHeaders.SET_COOKIE, clearRefreshCookie().toString())
                        .build()));
    }

    // POST요청전 CSRF토큰요청
    @GetMapping("/csrf")
    public Mono<ResponseEntity<ApiResponse<Map<String, String>>>> csrf(
            ServerWebExchange exchange
    ) {
        Mono<CsrfToken> csrfToken =
                exchange.getAttribute(CsrfToken.class.getName());

        if (csrfToken == null) {
            return Mono.error(new IllegalStateException(
                    "CSRF 토큰을 찾을 수 없습니다."
            ));
        }

        return csrfToken
                .subscribeOn(Schedulers.boundedElastic())
                .map(token -> ApiResponse.respond(
                        HttpStatus.OK,
                        "CSRF 토큰을 발급했습니다.",
                        Map.of(
                                "headerName", token.getHeaderName(),
                                "token", token.getToken()
                        )
                ));
    }

    // 로그인
    @PostMapping("/login")
    public Mono<ResponseEntity<ApiResponse<LoginResponse>>> login(
            @Valid @RequestBody LoginRequest request,
            ServerWebExchange exchange
    ) {
        return userService.authenticate(request)
                .flatMap(tokenService::issueTokens)
                .map(tokens -> {
                    exchange.getResponse().addCookie(
                            createRefreshCookie(tokens)
                    );

                    return ApiResponse.respond(
                            HttpStatus.OK,
                            "로그인에 성공했습니다.",
                            new LoginResponse(tokens.accessToken())
                    );
                });
    }

    // 토큰  리프레쉬 요청
    @PostMapping("/refresh")
    public Mono<ResponseEntity<ApiResponse<LoginResponse>>> refresh(
            @CookieValue(
                    name = REFRESH_COOKIE_NAME,
                    required = false
            ) String refreshToken,
            ServerWebExchange exchange
    ) {
        return tokenService.refreshTokens(refreshToken)
                .map(tokens -> {
                    exchange.getResponse().addCookie(
                            createRefreshCookie(tokens)
                    );

                    return ApiResponse.respond(
                            HttpStatus.OK,
                            "토큰을 재발급했습니다.",
                            new LoginResponse(tokens.accessToken())
                    );
                });
    }

    @PostMapping("/logout")
    public Mono<ResponseEntity<ApiResponse<Void>>> logout(
            @CookieValue(
                    name = REFRESH_COOKIE_NAME,
                    required = false
            ) String refreshToken,
            ServerWebExchange exchange
    ) {
        return tokenService.logout(refreshToken)
                .then(Mono.fromSupplier(() -> {
                    exchange.getResponse().addCookie(clearRefreshCookie());

                    return ApiResponse.<Void>respond(
                            HttpStatus.OK,
                            "로그아웃했습니다.",
                            null
                    );
                }));
    }

    private ResponseCookie createRefreshCookie(
            TokenService.TokenPair tokens
    ) {
        Duration remaining = Duration.between(
                OffsetDateTime.now(ZoneOffset.UTC),
                tokens.refreshExpiresAt()
        );

        return ResponseCookie.from(
                        REFRESH_COOKIE_NAME,
                        tokens.refreshToken()
                )
                .httpOnly(true)
                .secure(secureCookie)
                .sameSite("Lax")
                .path(REFRESH_COOKIE_PATH)
                .maxAge(remaining.isNegative() ? Duration.ZERO : remaining)
                .build();
    }

    private ResponseCookie clearRefreshCookie() {
        return ResponseCookie.from(REFRESH_COOKIE_NAME, "")
                .httpOnly(true)
                .secure(secureCookie)
                .sameSite("Lax")
                .path(REFRESH_COOKIE_PATH)
                .maxAge(Duration.ZERO)
                .build();
    }
}
