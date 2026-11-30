package com.ptssam.backendapi.global.security;

import com.ptssam.backendapi.domain.user.entity.User;
import com.ptssam.backendapi.domain.user.entity.UserRole;
import com.ptssam.backendapi.domain.user.repository.UserRepository;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Nested;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.context.ApplicationContext;
import org.springframework.context.annotation.Import;
import org.springframework.http.MediaType;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.security.access.prepost.PreAuthorize;
import org.springframework.security.config.annotation.method.configuration.EnableReactiveMethodSecurity;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.TestPropertySource;
import org.springframework.test.web.reactive.server.WebTestClient;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;
import reactor.core.publisher.Mono;

import java.time.Duration;
import java.util.Map;
import java.util.UUID;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.springframework.security.test.web.reactive.server.SecurityMockServerConfigurers.mockUser;
import static org.springframework.security.test.web.reactive.server.SecurityMockServerConfigurers.csrf;
import static org.springframework.security.test.web.reactive.server.SecurityMockServerConfigurers.springSecurity;

@SpringBootTest
@ActiveProfiles({"local", "test"})
@TestPropertySource("classpath:application-test.properties")
@Import(SecurityAuthorizationTest.RestrictedEndpoint.class)
@EnableReactiveMethodSecurity
@DisplayName("[공통] 인증 · 접근 권한")
class SecurityAuthorizationTest {

    private static final Duration DB_TIMEOUT = Duration.ofSeconds(10);

    @Autowired
    private ApplicationContext context;
    @Autowired
    private JwtService jwtService;
    @Autowired
    private UserRepository users;
    @Autowired
    private DatabaseClient databaseClient;

    private WebTestClient client;
    private Long createdUserId;

    @BeforeEach
    void setUp() {
        client = WebTestClient.bindToApplicationContext(context)
                .apply(springSecurity())
                .configureClient()
                .build();
    }

    @AfterEach
    void cleanUp() {
        if (createdUserId != null) {
            users.deleteById(createdUserId).block(DB_TIMEOUT);
        }
    }

    @Nested
    @DisplayName("회원가입 · 공개 접근·기본 역할")
    class Signup {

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
        @DisplayName("공개 회원가입 요청에 ADMIN을 보내도 USER로 저장된다")
        void signupUsesUserRole() {
            String email = UUID.randomUUID() + "@example.invalid";
            client.mutateWith(csrf()).post().uri("/user/signup").contentType(MediaType.APPLICATION_JSON)
                    .bodyValue(Map.of("email", email, "password", "Test1234!", "name", "가입 테스트", "role", "ADMIN"))
                    .exchange().expectStatus().isCreated();

            createdUserId = users.findByEmailAndDeletedAtIsNull(email).block(DB_TIMEOUT).getId();
            assertEquals(UserRole.USER.name(), users.findActiveRoleByIdAndAuthVersion(createdUserId, 0).block(DB_TIMEOUT));
        }
    }

    @Nested
    @DisplayName("보호 API · 인증·권한 검증")
    class Authorization {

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

        @Test
        @DisplayName("같은 JWT로 요청해도 승격·권한 회수·탈퇴가 바로 반영된다")
        void usesCurrentDatabaseRoleForAnExistingToken() {
            var user = users.save(User.builder().email(UUID.randomUUID() + "@example.invalid")
                    .name("역할 테스트").password("fixture-only").build()).block(DB_TIMEOUT);
            createdUserId = user.getId();
            String token = jwtService.createAccessToken(createdUserId, 0);

            adminRequest(token).expectStatus().isForbidden();

            databaseClient.sql("UPDATE users SET role = 'ADMIN' WHERE id = :id")
                    .bind("id", createdUserId).fetch().rowsUpdated().block(DB_TIMEOUT);
            adminRequest(token).expectStatus().isOk();

            databaseClient.sql("UPDATE users SET role = 'USER' WHERE id = :id")
                    .bind("id", createdUserId).fetch().rowsUpdated().block(DB_TIMEOUT);
            adminRequest(token).expectStatus().isForbidden();

            databaseClient.sql("UPDATE users SET deleted_at = CURRENT_TIMESTAMP WHERE id = :id")
                    .bind("id", createdUserId).fetch().rowsUpdated().block(DB_TIMEOUT);
            adminRequest(token).expectStatus().isUnauthorized();
        }

        @Test
        @DisplayName("존재하지 않는 사용자 ID로 발급된 JWT는 거부된다")
        void rejectsTokenForMissingUser() {
            adminRequest(jwtService.createAccessToken(Long.MAX_VALUE, 0)).expectStatus().isUnauthorized();
        }
    }

    private WebTestClient.ResponseSpec adminRequest(String token) {
        return client.get().uri("/admin/role-test").headers(headers -> headers.setBearerAuth(token)).exchange();
    }

    @RestController
    static class RestrictedEndpoint {
        @GetMapping("/security-test/admin")
        @PreAuthorize("hasRole('ADMIN')")
        Mono<String> admin() {
            return Mono.just("ok");
        }

        @GetMapping("/admin/role-test")
        Mono<String> roleTest() {
            return Mono.just("ok");
        }
    }
}
