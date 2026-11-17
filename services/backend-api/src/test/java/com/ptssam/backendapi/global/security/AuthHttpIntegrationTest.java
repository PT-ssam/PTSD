package com.ptssam.backendapi.global.security;

import com.ptssam.backendapi.domain.user.entity.User;
import com.ptssam.backendapi.domain.user.entity.UserRole;
import com.ptssam.backendapi.domain.user.repository.UserRepository;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Nested;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.context.annotation.Import;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseCookie;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.context.bean.override.mockito.MockitoBean;
import org.springframework.test.web.reactive.server.EntityExchangeResult;
import org.springframework.test.web.reactive.server.WebTestClient;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;
import reactor.core.publisher.Mono;
import com.ptssam.backendapi.global.config.BlockHoundConfig;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.ObjectMapper;

import java.time.Duration;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

// 실제 HTTP·Security·Controller·Service·JWT를 사용한다. DB와 Redis 경계만 대체한다.
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT, properties = {
        "spring.sql.init.mode=never",
        "spring.r2dbc.url=r2dbc:postgresql://localhost:5432/ptssam_test",
        "spring.r2dbc.pool.initial-size=0",
        "app.jwt.access-expiration-seconds=900",
        "app.jwt.refresh-expiration-seconds=604800",
        "app.cookie.secure=false"
})
@ActiveProfiles("test")
@Import(AuthHttpIntegrationTest.IdentityEndpoint.class)
@DisplayName("[API] 인증 · 로그인·재발급·로그아웃")
class AuthHttpIntegrationTest {
    // 단독 실행해도 local 프로필이나 다른 테스트의 설치 여부에 의존하지 않는다.
    static { BlockHoundConfig.installBlockHound(); }

    @DynamicPropertySource static void keys(DynamicPropertyRegistry registry) {
        registry.add("app.jwt.secret", () -> JwtServiceTest.ACCESS);
        registry.add("app.jwt.refresh-secret", () -> JwtServiceTest.REFRESH);
    }

    @MockitoBean UserRepository users;
    @MockitoBean RefreshTokenStore store;
    @Autowired PasswordEncoder encoder;
    @Autowired JwtService jwt;
    @Autowired ObjectMapper mapper;
    @LocalServerPort int port;
    private WebTestClient client;

    @BeforeEach void setUp() {
        client = WebTestClient.bindToServer().baseUrl("http://localhost:" + port)
                .responseTimeout(Duration.ofSeconds(10)).build();
        User user = User.builder().id(7L).email("test01@example.com")
                .password(encoder.encode("Test1234!")).name("테스트").build();
        when(users.findByEmailAndDeletedAtIsNull("test01@example.com")).thenReturn(Mono.just(user));
        when(users.findByEmailAndDeletedAtIsNull("missing@example.com")).thenReturn(Mono.empty());
        when(users.findById(7L)).thenReturn(Mono.just(user));
        when(users.findActiveRoleByIdAndAuthVersion(7L, 0)).thenReturn(Mono.just(UserRole.USER.name()));
        when(store.save(anyString(), anyLong(), any())).thenReturn(Mono.empty());
        when(store.rotate(anyString(), anyString(), anyLong(), any())).thenReturn(Mono.just(true));
        when(store.delete(anyString(), anyLong())).thenReturn(Mono.empty());
    }

    @Nested
    @DisplayName("GET /api/user/csrf · CSRF 발급")
    class Csrf {

        @Test @DisplayName("CSRF 발급은 인증 없이 가능하고 HttpOnly 쿠키를 설정한다")
        void csrfCookie() {
            var result = csrf();
            var cookie = result.getResponseCookies().getFirst("XSRF-TOKEN");
            assertNotNull(cookie);
            assertTrue(cookie.isHttpOnly());
            assertEquals("/", cookie.getPath());
        }
    }

    @Nested
    @DisplayName("POST /api/user/login · 로그인")
    class Login {

        @Test @DisplayName("로그인 성공은 accessToken JSON과 HttpOnly refreshToken 쿠키를 반환한다")
        void loginSuccess() {
            var result = login("Test1234!").expectStatus().isOk().expectBody().returnResult();
            String access = body(result).path("data").path("accessToken").asString();
            assertEquals(7L, jwt.validateAccessToken(access).userId());
            assertTrue(body(result).path("data").path("refreshToken").isMissingNode());
            var cookie = result.getResponseCookies().getFirst("refreshToken");
            assertNotNull(cookie);
            assertTrue(cookie.isHttpOnly());
            assertFalse(cookie.isSecure());
            assertEquals("Lax", cookie.getSameSite());
            assertEquals("/api/user", cookie.getPath());
            assertTrue(cookie.getMaxAge().toSeconds() > 604790);
            assertEquals(7L, jwt.validateRefreshToken(cookie.getValue()).userId());
        }

        @Test @DisplayName("잘못된 비밀번호는 401이며 refresh 쿠키를 발급하지 않는다")
        void loginFailure() {
            login("Wrong1234!").expectStatus().isUnauthorized()
                    .expectCookie().doesNotExist("refreshToken")
                    .expectBody().jsonPath("$.message").isEqualTo("이메일 또는 비밀번호가 올바르지 않습니다.");
        }

        @Test @DisplayName("로그인 요청에 CSRF가 없으면 403이다")
        void missingCsrf() {
            client.post().uri("/api/user/login").contentType(MediaType.APPLICATION_JSON)
                    .bodyValue(credentials("Test1234!")).exchange().expectStatus().isForbidden()
                    .expectBody().jsonPath("$.message").isEqualTo("CSRF 토큰이 없거나 유효하지 않습니다.");
            verifyNoInteractions(users, store);
        }

        @Test @DisplayName("CSRF 쿠키와 헤더가 다르면 403이다")
        void mismatchedCsrf() {
            var csrf = csrf();
            client.post().uri("/api/user/login").contentType(MediaType.APPLICATION_JSON)
                    .cookie("XSRF-TOKEN", csrf.getResponseCookies().getFirst("XSRF-TOKEN").getValue())
                    .header("X-XSRF-TOKEN", "invalid")
                    .bodyValue(credentials("Test1234!")).exchange().expectStatus().isForbidden();
            verifyNoInteractions(users, store);
        }
    }

    @Nested
    @DisplayName("POST /api/user/refresh · 토큰 재발급")
    class Refresh {

        @Test @DisplayName("재발급은 쿠키를 교체하고 새 액세스 토큰을 반환한다")
        void refreshSuccess() {
            var old = jwt.createRefreshToken(7L, 0);
            var result = post("/refresh", old.token(), null).expectStatus().isOk().expectBody().returnResult();
            var cookie = result.getResponseCookies().getFirst("refreshToken");
            assertNotNull(cookie);
            assertNotEquals(old.token(), cookie.getValue());
            assertEquals(7L, jwt.validateAccessToken(body(result).path("data").path("accessToken").asString()).userId());
            verify(store).rotate(eq(old.tokenId()), anyString(), eq(7L), any());
        }

        @Test @DisplayName("리프레시 쿠키 누락·위조·재사용은 401이다")
        void refreshFailures() {
            post("/refresh", null, null).expectStatus().isUnauthorized();
            post("/refresh", "broken", null).expectStatus().isUnauthorized();
            when(store.rotate(anyString(), anyString(), anyLong(), any())).thenReturn(Mono.just(false));
            post("/refresh", jwt.createRefreshToken(7L, 0).token(), null).expectStatus().isUnauthorized();
        }
    }

    @Nested
    @DisplayName("POST /api/user/logout · 로그아웃")
    class Logout {

        @Test @DisplayName("로그아웃은 저장소에서 삭제하고 쿠키를 만료시킨다")
        void logout() {
            var token = jwt.createRefreshToken(7L, 0);
            var result = post("/logout", token.token(), null).expectStatus().isOk().expectBody().returnResult();
            var cookie = result.getResponseCookies().getFirst("refreshToken");
            assertNotNull(cookie);
            assertEquals(Duration.ZERO, cookie.getMaxAge());
            assertEquals("/api/user", cookie.getPath());
            verify(store).delete(token.tokenId(), 7L);
        }
    }

    @Nested
    @DisplayName("보호 API · 인증·관리자 인가")
    class ProtectedAccess {

        @Test @DisplayName("유효한 Bearer 토큰은 사용자 ID를 인증 주체로 전달한다")
        void authenticatedPrincipal() {
            client.get().uri("/api/auth-test/me").headers(h -> h.setBearerAuth(jwt.createAccessToken(7L, 0)))
                    .exchange().expectStatus().isOk().expectBody().json("7");
        }

        @Test @DisplayName("실제 서버에서 /api/admin 경로는 ADMIN만 접근할 수 있다")
        void adminPathRequiresAdminRole() {
            String token = jwt.createAccessToken(7L, 0);
            client.get().uri("/api/admin/auth-test/me").headers(h -> h.setBearerAuth(token))
                    .exchange().expectStatus().isForbidden();

            when(users.findActiveRoleByIdAndAuthVersion(7L, 0)).thenReturn(Mono.just(UserRole.ADMIN.name()));
            client.get().uri("/api/admin/auth-test/me").headers(h -> h.setBearerAuth(token))
                    .exchange().expectStatus().isOk().expectBody().json("7");
        }

        @Test @DisplayName("토큰 없는 보호 API와 잘못된 Bearer 토큰은 401이다")
        void unauthenticated() {
            client.get().uri("/api/auth-test/me").exchange().expectStatus().isUnauthorized();
            client.get().uri("/api/auth-test/me").header(HttpHeaders.AUTHORIZATION, "Bearer broken")
                    .exchange().expectStatus().isUnauthorized();
            client.get().uri("/api/auth-test/me")
                    .headers(h -> h.setBearerAuth(jwt.createRefreshToken(7L, 0).token()))
                    .exchange().expectStatus().isUnauthorized();
        }
    }

    private WebTestClient.ResponseSpec login(String password) {
        return post("/login", null, credentials(password));
    }

    private WebTestClient.ResponseSpec post(String path, String refresh, Map<String, String> data) {
        var csrf = csrf();
        var request = client.post().uri("/api/user" + path)
                .cookie("XSRF-TOKEN", csrf.getResponseCookies().getFirst("XSRF-TOKEN").getValue())
                .header("X-XSRF-TOKEN", body(csrf).path("data").path("token").asString());
        if (refresh != null) request.cookie("refreshToken", refresh);
        if (data != null) request.contentType(MediaType.APPLICATION_JSON).bodyValue(data);
        return request.exchange();
    }

    private EntityExchangeResult<byte[]> csrf() {
        return client.get().uri("/api/user/csrf").exchange()
                .expectStatus().isOk().expectBody().returnResult();
    }

    private JsonNode body(EntityExchangeResult<byte[]> result) {
        return mapper.readTree(result.getResponseBody());
    }

    private Map<String, String> credentials(String password) {
        return Map.of("email", "test01@example.com", "password", password);
    }

    @RestController static class IdentityEndpoint {
        @GetMapping({"/auth-test/me", "/admin/auth-test/me"}) Mono<Long> me(@AuthenticationPrincipal Long userId) {
            return Mono.just(userId);
        }
    }
}
