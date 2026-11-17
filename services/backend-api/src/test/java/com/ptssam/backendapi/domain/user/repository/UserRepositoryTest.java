package com.ptssam.backendapi.domain.user.repository;

import com.ptssam.backendapi.domain.user.entity.User;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Nested;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.TestPropertySource;

import java.time.Duration;
import java.time.OffsetDateTime;
import java.util.UUID;

import static org.junit.jupiter.api.Assertions.*;

@DisplayName("[저장소] 회원 · 저장·조회")
@SpringBootTest
@ActiveProfiles({"local", "test"})
@TestPropertySource("classpath:application-test.properties")
class UserRepositoryTest {

    private static final Duration TIMEOUT = Duration.ofSeconds(10);

    @Autowired
    private UserRepository userRepository;

    private Long createdUserId;

    @AfterEach
    void cleanUp() {
        if (createdUserId != null) {
            userRepository.deleteById(createdUserId).block(TIMEOUT);
        }
    }

    @Nested
    @DisplayName("사용자 저장")
    class SaveUser {
        @Test
        @DisplayName("사용자를 저장하면 생성·수정 시각이 DB에 기록된다")
        void savesUserWithTimestamps() {
            String email = testEmail();
            User saved = saveUser(email, null);
            User found = userRepository.findById(saved.getId()).block(TIMEOUT);

            assertNotNull(found);
            assertEquals(email, found.getEmail());
            assertNotNull(found.getCreatedAt());
            assertNotNull(found.getUpdatedAt());
        }
    }

    @Nested
    @DisplayName("로그인용 사용자 조회")
    class FindActiveUser {
        @Test
        @DisplayName("활성 사용자는 이메일로 조회된다")
        void findsActiveUser() {
            String email = testEmail();
            User saved = saveUser(email, null);
            User found = userRepository.findByEmailAndDeletedAtIsNull(email).block(TIMEOUT);

            assertNotNull(found);
            assertEquals(saved.getId(), found.getId());
        }

        @Test
        @DisplayName("탈퇴 사용자는 조회되지 않는다")
        void excludesDeletedUser() {
            String email = testEmail();
            saveUser(email, OffsetDateTime.now());

            assertNull(userRepository.findByEmailAndDeletedAtIsNull(email).block(TIMEOUT));
        }

        @Test
        @DisplayName("없는 이메일은 조회되지 않는다")
        void excludesUnknownEmail() {
            assertNull(userRepository.findByEmailAndDeletedAtIsNull(testEmail()).block(TIMEOUT));
        }
    }

    @Nested
    @DisplayName("이메일 존재 확인")
    class EmailExists {
        @Test
        @DisplayName("활성 사용자의 이메일은 존재한다")
        void findsActiveEmail() {
            String email = testEmail();
            saveUser(email, null);

            assertEquals(Boolean.TRUE, userRepository.existsByEmailAndDeletedAtIsNull(email).block(TIMEOUT));
        }

        @Test
        @DisplayName("탈퇴 사용자의 이메일은 활성 이메일 중복 검사에서 제외된다")
        void excludesDeletedEmail() {
            String email = testEmail();
            saveUser(email, OffsetDateTime.now());

            assertEquals(Boolean.FALSE, userRepository.existsByEmailAndDeletedAtIsNull(email).block(TIMEOUT));
        }

        @Test
        @DisplayName("없는 이메일은 존재하지 않는다")
        void excludesUnknownEmail() {
            assertEquals(Boolean.FALSE, userRepository.existsByEmailAndDeletedAtIsNull(testEmail()).block(TIMEOUT));
        }
    }

    private User saveUser(String email, OffsetDateTime deletedAt) {
        User user = User.builder()
                .email(email)
                .password("test-password-hash")
                .name("테스트 사용자")
                .deletedAt(deletedAt)
                .build();

        User saved = userRepository.save(user).block(TIMEOUT);
        assertNotNull(saved);
        assertNotNull(saved.getId());
        createdUserId = saved.getId();
        return saved;
    }

    private static String testEmail() {
        return "test-" + UUID.randomUUID() + "@example.invalid";
    }
}
