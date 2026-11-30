package com.ptssam.backendapi.domain.user.service;

import com.ptssam.backendapi.domain.user.dto.LoginRequest;
import com.ptssam.backendapi.domain.user.entity.User;
import com.ptssam.backendapi.domain.user.repository.UserProfileRepository;
import com.ptssam.backendapi.domain.user.repository.UserRepository;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpStatus;
import org.springframework.security.crypto.bcrypt.BCryptPasswordEncoder;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Mono;

import java.time.Duration;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

@DisplayName("[서비스] 회원 · 로그인 자격 검증")
class UserAuthenticationTest {

    private static final Duration TIMEOUT = Duration.ofSeconds(5);
    private static final String EMAIL = "login@example.invalid";
    private static final String PASSWORD = "Test1234!";
    private static final String FAILURE_MESSAGE = "이메일 또는 비밀번호가 올바르지 않습니다.";

    private UserRepository userRepository;
    private BCryptPasswordEncoder passwordEncoder;
    private UserService userService;

    @BeforeEach
    void setUp() {
        userRepository = mock(UserRepository.class);
        passwordEncoder = new BCryptPasswordEncoder(4);
        userService = new UserService(userRepository, mock(UserProfileRepository.class), passwordEncoder,
                mock(com.ptssam.backendapi.global.security.JwtService.class));
    }

    @Test
    @DisplayName("활성 사용자와 올바른 비밀번호는 인증에 성공한다")
    void authenticatesActiveUser() {
        User user = userWithPassword(PASSWORD);
        when(userRepository.findByEmailAndDeletedAtIsNull(EMAIL)).thenReturn(Mono.just(user));

        User result = userService.authenticate(new LoginRequest(EMAIL, PASSWORD)).block(TIMEOUT);

        assertNotNull(result);
        assertEquals(user.getId(), result.getId());
        verify(userRepository).findByEmailAndDeletedAtIsNull(EMAIL);
    }

    @Test
    @DisplayName("비밀번호가 틀리면 동일한 401 오류를 반환한다")
    void rejectsIncorrectPassword() {
        when(userRepository.findByEmailAndDeletedAtIsNull(EMAIL)).thenReturn(Mono.just(userWithPassword(PASSWORD)));

        assertInvalidCredentials(new LoginRequest(EMAIL, "wrong-password"));
    }

    @Test
    @DisplayName("활성 사용자가 없으면 동일한 401 오류를 반환한다")
    void rejectsMissingOrDeletedUser() {
        // Repository의 활성 사용자 조회가 빈 결과를 반환하는 상황.
        // 실제 탈퇴 사용자 제외 쿼리는 UserRepositoryTest에서 별도 검증한다.
        when(userRepository.findByEmailAndDeletedAtIsNull(EMAIL)).thenReturn(Mono.empty());

        assertInvalidCredentials(new LoginRequest(EMAIL, PASSWORD));
    }

    @Test
    @DisplayName("72바이트를 초과한 비밀번호는 같은 앞부분이 맞아도 거절한다")
    void rejectsPasswordOverBcryptByteLimit() {
        String passwordAtLimit = "a".repeat(72);
        when(userRepository.findByEmailAndDeletedAtIsNull(EMAIL)).thenReturn(Mono.just(userWithPassword(passwordAtLimit)));

        assertInvalidCredentials(new LoginRequest(EMAIL, passwordAtLimit + "b"));
    }

    private User userWithPassword(String password) {
        return User.builder()
                .id(1L)
                .email(EMAIL)
                .password(passwordEncoder.encode(password))
                .name("테스트")
                .build();
    }

    private void assertInvalidCredentials(LoginRequest request) {
        ResponseStatusException exception = assertThrows(ResponseStatusException.class,
                () -> userService.authenticate(request).block(TIMEOUT));
        assertEquals(HttpStatus.UNAUTHORIZED, exception.getStatusCode());
        assertEquals(FAILURE_MESSAGE, exception.getReason());
    }
}
