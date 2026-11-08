package com.ptssam.backendapi.global.security;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.context.ApplicationContext;
import org.springframework.context.annotation.Import;
import org.springframework.http.MediaType;
import org.springframework.security.access.prepost.PreAuthorize;
import org.springframework.security.config.annotation.method.configuration.EnableReactiveMethodSecurity;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.TestPropertySource;
import org.springframework.test.web.reactive.server.WebTestClient;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;
import reactor.core.publisher.Mono;

import static org.springframework.security.test.web.reactive.server.SecurityMockServerConfigurers.mockUser;
import static org.springframework.security.test.web.reactive.server.SecurityMockServerConfigurers.csrf;
import static org.springframework.security.test.web.reactive.server.SecurityMockServerConfigurers.springSecurity;

@SpringBootTest
@ActiveProfiles({"local", "test"})
@TestPropertySource("classpath:application-test.properties")
@Import(SecurityAuthorizationTest.RestrictedEndpoint.class)
@EnableReactiveMethodSecurity
@DisplayName("Security 인증·인가")
class SecurityAuthorizationTest {

    @Autowired
    private ApplicationContext context;

    private WebTestClient client;

    @BeforeEach
    void setUp() {
        client = WebTestClient.bindToApplicationContext(context)
                .apply(springSecurity())
                .configureClient()
                .build();
    }

    @Test
    @DisplayName("회원가입 경로는 인증 없이 접근할 수 있다")
    void signupIsPublic() {
        client.mutateWith(csrf()).post().uri("/user/signup")
                .contentType(MediaType.APPLICATION_JSON)
                .bodyValue("{\"email\":\"\",\"password\":\"Test1234!\",\"name\":\"테스트\"}")
                .exchange()
                .expectStatus().isBadRequest()
                .expectBody().jsonPath("$.status").isEqualTo(400);
    }

    @Test
    @DisplayName("인증되지 않은 사용자의 보호 API 접근은 401을 반환한다")
    void unauthenticatedAccess() {
        client.get().uri("/security-test/admin").exchange()
                .expectStatus().isUnauthorized()
                .expectHeader().contentTypeCompatibleWith(MediaType.APPLICATION_JSON)
                .expectBody().jsonPath("$.status").isEqualTo(401)
                .jsonPath("$.message").isEqualTo("인증이 필요합니다.");
    }

    @Test
    @DisplayName("인증됐지만 권한이 부족한 사용자는 403을 반환한다")
    void authenticatedUserWithoutPermission() {
        client.mutateWith(mockUser("user").roles("USER"))
                .get().uri("/security-test/admin").exchange()
                .expectStatus().isForbidden()
                .expectHeader().contentTypeCompatibleWith(MediaType.APPLICATION_JSON)
                .expectBody().jsonPath("$.status").isEqualTo(403)
                .jsonPath("$.message").isEqualTo("접근 권한이 없습니다.");
    }

    @Test
    @DisplayName("필요한 권한이 있는 사용자는 보호 API에 접근한다")
    void authenticatedUserWithPermission() {
        client.mutateWith(mockUser("admin").roles("ADMIN"))
                .get().uri("/security-test/admin").exchange()
                .expectStatus().isOk();
    }

    @RestController
    static class RestrictedEndpoint {
        @GetMapping("/security-test/admin")
        @PreAuthorize("hasRole('ADMIN')")
        Mono<String> admin() {
            return Mono.just("ok");
        }
    }
}
