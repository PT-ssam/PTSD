package com.ptssam.backendapi.domain.admin.service;

import com.ptssam.backendapi.domain.admin.dto.AdminDtos.AdminOverviewResponse;
import com.ptssam.backendapi.domain.admin.dto.AdminDtos.AdminProjectItem;
import com.ptssam.backendapi.domain.admin.dto.AdminDtos.AdminUserItem;
import com.ptssam.backendapi.domain.admin.dto.AdminDtos.CreateAdminUserRequest;
import com.ptssam.backendapi.domain.admin.repository.AdminRepository;
import com.ptssam.backendapi.domain.sessions.repository.SessionRepository;
import com.ptssam.backendapi.domain.user.entity.UserRole;
import com.ptssam.backendapi.domain.user.repository.UserRepository;
import com.ptssam.backendapi.domain.user.service.PasswordPolicy;
import org.springframework.http.HttpStatus;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.stereotype.Service;
import org.springframework.transaction.ReactiveTransactionManager;
import org.springframework.transaction.TransactionDefinition;
import org.springframework.transaction.reactive.TransactionalOperator;
import org.springframework.transaction.support.DefaultTransactionDefinition;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Mono;
import reactor.core.scheduler.Schedulers;

import java.util.List;
import java.util.Locale;
import java.util.Map;

@Service
public class AdminService {

    private final AdminRepository adminRepository;
    private final UserRepository userRepository;
    private final SessionRepository sessionRepository;
    private final PasswordEncoder passwordEncoder;
    private final TransactionalOperator transactions;

    public AdminService(AdminRepository adminRepository,
                        UserRepository userRepository,
                        SessionRepository sessionRepository,
                        PasswordEncoder passwordEncoder,
                        ReactiveTransactionManager transactionManager) {
        this.adminRepository = adminRepository;
        this.userRepository = userRepository;
        this.sessionRepository = sessionRepository;
        this.passwordEncoder = passwordEncoder;
        var definition = new DefaultTransactionDefinition();
        definition.setIsolationLevel(TransactionDefinition.ISOLATION_READ_COMMITTED);
        this.transactions = TransactionalOperator.create(transactionManager, definition);
    }

    public Mono<List<AdminUserItem>> listUsers() {
        return adminRepository.findAllActiveUsers().collectList();
    }

    public Mono<AdminUserItem> createUser(long actorUserId, int actorAuthVersion, CreateAdminUserRequest request) {
        if (PasswordPolicy.exceedsBcryptLimit(request.password())) {
            return Mono.error(new ResponseStatusException(HttpStatus.BAD_REQUEST, "비밀번호가 허용 길이를 초과했습니다."));
        }
        String email = request.email().trim().toLowerCase(Locale.ROOT);
        String name = request.name().trim();
        UserRole role = request.role() != null ? request.role() : UserRole.USER;

        return Mono.fromCallable(() -> passwordEncoder.encode(request.password()))
                .subscribeOn(Schedulers.boundedElastic())
                .flatMap(hash -> transactions.transactional(
                        adminRepository.lockAdminMutation()
                                .then(Mono.defer(() -> verifyActiveAdmin(actorUserId, actorAuthVersion)))
                                .then(Mono.defer(() -> adminRepository.existsActiveEmail(email)))
                                .flatMap(exists -> Boolean.TRUE.equals(exists)
                                        ? Mono.error(new ResponseStatusException(HttpStatus.CONFLICT, "이미 등록된 이메일입니다."))
                                        : adminRepository.insertUser(email, hash, name, role))
                ));
    }

    public Mono<AdminUserItem> updateRole(long actorUserId, int actorAuthVersion, long targetUserId, UserRole role) {
        if (actorUserId == targetUserId) {
            return Mono.error(new ResponseStatusException(HttpStatus.BAD_REQUEST, "본인의 권한은 변경할 수 없습니다."));
        }
        return transactions.transactional(
                adminRepository.lockAdminMutation()
                        .then(Mono.defer(() -> verifyActiveAdmin(actorUserId, actorAuthVersion)))
                        .then(Mono.defer(() -> adminRepository.lockActiveAdminIds().collectList()))
                        .flatMap(adminIds -> {
                            if (role != UserRole.ADMIN && adminIds.contains(targetUserId) && adminIds.size() <= 1) {
                                return Mono.error(new ResponseStatusException(HttpStatus.CONFLICT, "최소 1명의 관리자가 남아 있어야 합니다."));
                            }
                            return adminRepository.updateUserRole(targetUserId, role)
                                    .switchIfEmpty(Mono.error(new ResponseStatusException(HttpStatus.NOT_FOUND, "사용자를 찾을 수 없습니다.")));
                        })
        );
    }

    public Mono<Void> resetPassword(long actorUserId, int actorAuthVersion, long targetUserId, String rawPassword) {
        if (PasswordPolicy.exceedsBcryptLimit(rawPassword)) {
            return Mono.error(new ResponseStatusException(HttpStatus.BAD_REQUEST, "비밀번호가 허용 길이를 초과했습니다."));
        }
        return Mono.fromCallable(() -> passwordEncoder.encode(rawPassword))
                .subscribeOn(Schedulers.boundedElastic())
                .flatMap(hash -> transactions.transactional(
                        adminRepository.lockAdminMutation()
                                .then(Mono.defer(() -> verifyActiveAdmin(actorUserId, actorAuthVersion)))
                                .then(Mono.defer(() -> userRepository.lockActiveUser(targetUserId)))
                                .switchIfEmpty(Mono.error(new ResponseStatusException(HttpStatus.NOT_FOUND, "사용자를 찾을 수 없습니다.")))
                                .flatMap(sessionRepository::hasInProgress)
                                .flatMap(inProgress -> Boolean.TRUE.equals(inProgress)
                                        ? Mono.error(new ResponseStatusException(HttpStatus.CONFLICT, "진행 중인 세션이 있어 비밀번호를 초기화할 수 없습니다."))
                                        : adminRepository.resetPassword(targetUserId, hash))
                                .filter(updated -> updated > 0)
                                .switchIfEmpty(Mono.error(new ResponseStatusException(HttpStatus.NOT_FOUND, "사용자를 찾을 수 없습니다.")))
                                .then()
                ));
    }

    public Mono<Void> deleteUser(long actorUserId, int actorAuthVersion, long targetUserId) {
        if (actorUserId == targetUserId) {
            return Mono.error(new ResponseStatusException(HttpStatus.BAD_REQUEST, "본인 계정은 삭제할 수 없습니다."));
        }
        return transactions.transactional(
                adminRepository.lockAdminMutation()
                        .then(Mono.defer(() -> verifyActiveAdmin(actorUserId, actorAuthVersion)))
                        .then(Mono.defer(() -> adminRepository.lockActiveAdminIds().collectList()))
                        .flatMap(adminIds -> {
                            if (adminIds.contains(targetUserId) && adminIds.size() <= 1) {
                                return Mono.error(new ResponseStatusException(HttpStatus.CONFLICT, "최소 1명의 관리자가 남아 있어야 합니다."));
                            }
                            return userRepository.lockActiveUser(targetUserId)
                                    .switchIfEmpty(Mono.error(new ResponseStatusException(HttpStatus.NOT_FOUND, "사용자를 찾을 수 없습니다.")))
                                    .flatMap(sessionRepository::hasInProgress)
                                    .flatMap(inProgress -> Boolean.TRUE.equals(inProgress)
                                            ? Mono.error(new ResponseStatusException(HttpStatus.CONFLICT, "진행 중인 세션이 있어 계정을 삭제할 수 없습니다."))
                                            : adminRepository.softDeleteUser(targetUserId))
                                    .filter(updated -> updated > 0)
                                    .switchIfEmpty(Mono.error(new ResponseStatusException(HttpStatus.NOT_FOUND, "사용자를 찾을 수 없습니다.")))
                                    .then();
                        })
        );
    }

    private Mono<Void> verifyActiveAdmin(long actorUserId, int actorAuthVersion) {
        return adminRepository.isActiveAdmin(actorUserId, actorAuthVersion)
                .filter(Boolean.TRUE::equals)
                .switchIfEmpty(Mono.error(new ResponseStatusException(HttpStatus.FORBIDDEN, "관리자 권한이 없습니다.")))
                .then();
    }

    public Mono<AdminOverviewResponse> getOverview() {
        return Mono.zip(
                adminRepository.countActiveUsers(),
                adminRepository.countActiveAdmins(),
                adminRepository.countProjectsByStatus(),
                adminRepository.countSessionsByStatus(),
                adminRepository.countParsingJobsByStatus(),
                adminRepository.countEmbeddingJobsByStatus(),
                adminRepository.countEvaluationJobsByStatus(),
                adminRepository.findRecentFailedJobs(20).collectList()
        ).map(t -> {
            Map<String, Long> projects = t.getT3();
            Map<String, Long> sessions = t.getT4();
            long totalProjects = projects.values().stream().mapToLong(Long::longValue).sum();
            long totalSessions = sessions.values().stream().mapToLong(Long::longValue).sum();
            return new AdminOverviewResponse(
                    t.getT1(),
                    t.getT2(),
                    totalProjects,
                    projects,
                    totalSessions,
                    sessions,
                    t.getT5(),
                    t.getT6(),
                    t.getT7(),
                    t.getT8()
            );
        });
    }

    public Mono<List<AdminProjectItem>> listProjects(int limit) {
        int safeLimit = Math.max(1, Math.min(limit, 200));
        return adminRepository.findAllProjects(safeLimit).collectList();
    }
}
