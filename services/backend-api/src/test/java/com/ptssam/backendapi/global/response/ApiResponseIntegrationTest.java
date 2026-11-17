package com.ptssam.backendapi.global.response;

import com.ptssam.backendapi.domain.user.repository.UserRepository;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Nested;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.http.MediaType;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.TestPropertySource;
import org.springframework.test.web.reactive.server.WebTestClient;
import tools.jackson.databind.ObjectMapper;

import java.time.Duration;
import java.util.Map;
import java.util.UUID;

@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT)
@ActiveProfiles({"local", "test"})
@TestPropertySource("classpath:application-test.properties")
@DisplayName("[공통] API · 성공·오류 응답 형식")
class ApiResponseIntegrationTest {

    @LocalServerPort
    private int port;

    @Autowired
    private UserRepository userRepository;

    @Autowired
    private ObjectMapper objectMapper;

    private WebTestClient client;
    private final String email = "response-" + UUID.randomUUID() + "@example.invalid";

    @BeforeEach
    void setUp() {
        client = WebTestClient.bindToServer().baseUrl("http://localhost:" + port).build();
    }

    @AfterEach
    void cleanUp() {
        userRepository.findByEmailAndDeletedAtIsNull(email)
                .flatMap(user -> userRepository.deleteById(user.getId()))
                .block(Duration.ofSeconds(10));
    }

    @Nested
    @DisplayName("성공 응답 · 회원가입")
    class Success {

        @Test
        @DisplayName("회원가입 성공 시 201과 공통 응답을 반환한다")
        void signupSuccess() {
            signUp(validRequest())
                    .expectStatus().isCreated()
                    .expectBody()
                    .jsonPath("$.status").isEqualTo(201)
                    .jsonPath("$.message").isEqualTo("회원가입이 완료됐습니다.")
                    .jsonPath("$.timestamp").isNotEmpty()
                    .jsonPath("$.data.userId").isNumber();
        }
    }

    @Nested
    @DisplayName("오류 응답 · 중복·입력·인증")
    class Failure {

        @Test
        @DisplayName("이메일 중복은 409와 공통 오류 응답을 반환한다")
        void duplicateEmail() {
            signUp(validRequest()).expectStatus().isCreated();

            signUp(validRequest())
                    .expectStatus().isEqualTo(409)
                    .expectBody()
                    .jsonPath("$.status").isEqualTo(409)
                    .jsonPath("$.message").isEqualTo("현재 사용중인 이메일입니다.")
                    .jsonPath("$.timestamp").isNotEmpty()
                    .jsonPath("$.data").isEmpty();
        }

        @Test
        @DisplayName("입력 오류는 400과 공통 오류 응답을 반환한다")
        void invalidInput() {
            signUp(Map.of("email", "", "password", "Test1234!", "name", "테스트"))
                    .expectStatus().isBadRequest()
                    .expectBody()
                    .jsonPath("$.status").isEqualTo(400)
                    .jsonPath("$.message").isNotEmpty()
                    .jsonPath("$.timestamp").isNotEmpty()
                    .jsonPath("$.data").isEmpty();
        }

        @Test
        @DisplayName("인증이 필요한 경로는 401과 공통 오류 응답을 반환한다")
        void unauthenticated() {
            client.get().uri("/api/protected-test").exchange()
                    .expectStatus().isUnauthorized()
                    .expectBody()
                    .jsonPath("$.status").isEqualTo(401)
                    .jsonPath("$.message").isEqualTo("인증이 필요합니다.")
                    .jsonPath("$.timestamp").isNotEmpty()
                    .jsonPath("$.data").isEmpty();
        }
    }

    private WebTestClient.ResponseSpec signUp(Map<String, String> request) {
        var csrf = client.get().uri("/api/user/csrf").exchange()
                .expectStatus().isOk().expectBody().returnResult();
        var token = objectMapper.readTree(csrf.getResponseBody()).path("data").path("token").asString();
        return client.post().uri("/api/user/signup")
                .cookie("XSRF-TOKEN", csrf.getResponseCookies().getFirst("XSRF-TOKEN").getValue())
                .header("X-XSRF-TOKEN", token)
                .contentType(MediaType.APPLICATION_JSON)
                .bodyValue(request)
                .exchange();
    }

    private Map<String, String> validRequest() {
        return Map.of("email", email, "password", "Test1234!", "name", "테스트");
    }
}
