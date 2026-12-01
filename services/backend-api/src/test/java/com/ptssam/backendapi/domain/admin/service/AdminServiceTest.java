package com.ptssam.backendapi.domain.admin.service;

import com.ptssam.backendapi.domain.admin.dto.AdminDtos.AdminUserItem;
import com.ptssam.backendapi.domain.admin.dto.AdminDtos.CreateAdminUserRequest;
import com.ptssam.backendapi.domain.admin.repository.AdminRepository;
import com.ptssam.backendapi.domain.sessions.repository.SessionRepository;
import com.ptssam.backendapi.domain.user.entity.UserRole;
import com.ptssam.backendapi.domain.user.repository.UserRepository;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.http.HttpStatus;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.transaction.ReactiveTransaction;
import org.springframework.transaction.ReactiveTransactionManager;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;
import reactor.test.StepVerifier;

import java.time.OffsetDateTime;
import java.util.Map;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.lenient;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

@ExtendWith(MockitoExtension.class)
class AdminServiceTest {

    @Mock
    private AdminRepository adminRepository;

    @Mock
    private UserRepository userRepository;

    @Mock
    private SessionRepository sessionRepository;

    @Mock
    private PasswordEncoder passwordEncoder;

    @Mock
    private ReactiveTransactionManager transactionManager;

    private AdminService adminService;

    @BeforeEach
    void setUp() {
        ReactiveTransaction tx = mock(ReactiveTransaction.class);
        lenient().when(transactionManager.getReactiveTransaction(any())).thenReturn(Mono.just(tx));
        lenient().when(transactionManager.commit(any())).thenReturn(Mono.empty());
        lenient().when(transactionManager.rollback(any())).thenReturn(Mono.empty());
        lenient().when(adminRepository.lockAdminMutation()).thenReturn(Mono.empty());
        lenient().when(adminRepository.isActiveAdmin(1L, 0)).thenReturn(Mono.just(true));
        adminService = new AdminService(adminRepository, userRepository, sessionRepository, passwordEncoder, transactionManager);
    }

    @Test
    void createUserRejectsDuplicateEmail() {
        when(passwordEncoder.encode("Test1234!")).thenReturn("HASHED");
        when(adminRepository.existsActiveEmail("dup@ptsd.demo")).thenReturn(Mono.just(true));

        StepVerifier.create(adminService.createUser(1L, 0,
                new CreateAdminUserRequest(" DUP@ptsd.demo ", "테스터", "Test1234!", UserRole.USER)))
                .expectErrorSatisfies(err -> {
                    assertThat(err).isInstanceOf(ResponseStatusException.class);
                    assertThat(((ResponseStatusException) err).getStatusCode()).isEqualTo(HttpStatus.CONFLICT);
                })
                .verify();
    }

    @Test
    void createUserRejectsDemotedActor() {
        when(passwordEncoder.encode("Test1234!")).thenReturn("HASHED");
        when(adminRepository.isActiveAdmin(1L, 0)).thenReturn(Mono.just(false));

        StepVerifier.create(adminService.createUser(1L, 0,
                new CreateAdminUserRequest("new@ptsd.demo", "신규", "Test1234!", UserRole.USER)))
                .expectErrorSatisfies(err -> {
                    assertThat(err).isInstanceOf(ResponseStatusException.class);
                    assertThat(((ResponseStatusException) err).getStatusCode()).isEqualTo(HttpStatus.FORBIDDEN);
                })
                .verify();
    }

    @Test
    void createUserRejectsPasswordExceedingBcryptLimit() {
        String tooLong = "a".repeat(73);
        StepVerifier.create(adminService.createUser(1L, 0,
                new CreateAdminUserRequest("new@ptsd.demo", "신규", tooLong, UserRole.USER)))
                .expectErrorSatisfies(err -> {
                    assertThat(err).isInstanceOf(ResponseStatusException.class);
                    assertThat(((ResponseStatusException) err).getStatusCode()).isEqualTo(HttpStatus.BAD_REQUEST);
                })
                .verify();
    }

    @Test
    void createUserEncodesPasswordAndInserts() {
        when(adminRepository.existsActiveEmail("new@ptsd.demo")).thenReturn(Mono.just(false));
        when(passwordEncoder.encode("Test1234!")).thenReturn("HASHED");
        AdminUserItem saved = new AdminUserItem("10", "new@ptsd.demo", "신규", UserRole.USER, null, null, OffsetDateTime.now());
        when(adminRepository.insertUser("new@ptsd.demo", "HASHED", "신규", UserRole.USER)).thenReturn(Mono.just(saved));

        StepVerifier.create(adminService.createUser(1L, 0,
                new CreateAdminUserRequest("NEW@ptsd.demo", " 신규 ", "Test1234!", null)))
                .expectNext(saved)
                .verifyComplete();
    }

    @Test
    void updateRoleBlocksSelfChange() {
        StepVerifier.create(adminService.updateRole(1L, 0, 1L, UserRole.USER))
                .expectErrorSatisfies(err -> {
                    assertThat(err).isInstanceOf(ResponseStatusException.class);
                    assertThat(((ResponseStatusException) err).getStatusCode()).isEqualTo(HttpStatus.BAD_REQUEST);
                })
                .verify();
    }

    @Test
    void deleteUserBlocksWhenTargetHasInProgressSession() {
        when(adminRepository.lockActiveAdminIds()).thenReturn(Flux.just(1L, 2L));
        when(userRepository.lockActiveUser(2L)).thenReturn(Mono.just(2L));
        when(sessionRepository.hasInProgress(2L)).thenReturn(Mono.just(true));

        StepVerifier.create(adminService.deleteUser(1L, 0, 2L))
                .expectErrorSatisfies(err -> {
                    assertThat(err).isInstanceOf(ResponseStatusException.class);
                    assertThat(((ResponseStatusException) err).getStatusCode()).isEqualTo(HttpStatus.CONFLICT);
                })
                .verify();
    }

    @Test
    void resetPasswordBlocksWhenTargetHasInProgressSession() {
        when(passwordEncoder.encode("NewPass123!")).thenReturn("HASHED");
        when(userRepository.lockActiveUser(2L)).thenReturn(Mono.just(2L));
        when(sessionRepository.hasInProgress(2L)).thenReturn(Mono.just(true));

        StepVerifier.create(adminService.resetPassword(1L, 0, 2L, "NewPass123!"))
                .expectErrorSatisfies(err -> {
                    assertThat(err).isInstanceOf(ResponseStatusException.class);
                    assertThat(((ResponseStatusException) err).getStatusCode()).isEqualTo(HttpStatus.CONFLICT);
                })
                .verify();
    }

    @Test
    void getOverviewAggregatesTotals() {
        when(adminRepository.countActiveUsers()).thenReturn(Mono.just(5L));
        when(adminRepository.countActiveAdmins()).thenReturn(Mono.just(1L));
        when(adminRepository.countProjectsByStatus()).thenReturn(Mono.just(Map.of("READY", 3L, "FAILED", 1L)));
        when(adminRepository.countSessionsByStatus()).thenReturn(Mono.just(Map.of("EVALUATED", 4L, "IN_PROGRESS", 1L)));
        when(adminRepository.countParsingJobsByStatus()).thenReturn(Mono.just(Map.of("SUCCEEDED", 6L)));
        when(adminRepository.countEmbeddingJobsByStatus()).thenReturn(Mono.just(Map.of("SUCCEEDED", 6L)));
        when(adminRepository.countEvaluationJobsByStatus()).thenReturn(Mono.just(Map.of("SUCCEEDED", 4L)));
        when(adminRepository.findRecentFailedJobs(20)).thenReturn(Flux.empty());

        StepVerifier.create(adminService.getOverview())
                .assertNext(res -> {
                    assertThat(res.totalUsers()).isEqualTo(5L);
                    assertThat(res.adminUsers()).isEqualTo(1L);
                    assertThat(res.totalProjects()).isEqualTo(4L);
                    assertThat(res.totalSessions()).isEqualTo(5L);
                    assertThat(res.recentFailedJobs()).isEmpty();
                })
                .verifyComplete();
    }
}
