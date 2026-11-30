package com.ptssam.backendapi.domain.user.service;

import com.ptssam.backendapi.domain.sessions.repository.SessionRepository;
import com.ptssam.backendapi.domain.user.repository.UserRepository;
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

@Service
public class AccountWithdrawalService {

    private final UserRepository users;
    private final SessionRepository sessions;
    private final PasswordEncoder passwordEncoder;
    private final TransactionalOperator transactions;

    public AccountWithdrawalService(UserRepository users, SessionRepository sessions,
                                    PasswordEncoder passwordEncoder, ReactiveTransactionManager transactionManager) {
        this.users = users;
        this.sessions = sessions;
        this.passwordEncoder = passwordEncoder;
        var definition = new DefaultTransactionDefinition();
        definition.setIsolationLevel(TransactionDefinition.ISOLATION_READ_COMMITTED);
        this.transactions = TransactionalOperator.create(transactionManager, definition);
    }

    // 비밀번호를 먼저 검증하고, 진행 중인 세션이 없을 때만 계정을 소프트 삭제한다.
    public Mono<Void> withdraw(long userId, String currentPassword) {
        if (PasswordPolicy.exceedsBcryptLimit(currentPassword)) {
            return Mono.error(invalidPassword());
        }

        return users.findActivePasswordHash(userId)
                .switchIfEmpty(Mono.error(AccountWithdrawalService::inactiveAccount))
                .flatMap(hash -> Mono.fromCallable(() -> passwordEncoder.matches(currentPassword, hash))
                        .subscribeOn(Schedulers.boundedElastic())
                        .filter(Boolean.TRUE::equals)
                        .switchIfEmpty(Mono.error(AccountWithdrawalService::invalidPassword))
                        .thenReturn(hash))
                .flatMap(hash -> transactions.transactional(softDelete(userId, hash)));
    }

    private Mono<Void> softDelete(long userId, String verifiedHash) {
        // 사용자 잠금을 획득한 다음 문장에서 최신 세션 상태를 확인한다.
        return users.lockActiveUser(userId)
                .switchIfEmpty(Mono.error(AccountWithdrawalService::inactiveAccount))
                .flatMap(sessions::hasInProgress)
                .flatMap(inProgress -> inProgress
                        ? Mono.error(new ResponseStatusException(HttpStatus.CONFLICT, "진행 중인 세션을 종료한 뒤 탈퇴할 수 있습니다."))
                        : users.softDelete(userId, verifiedHash))
                .filter(Boolean.TRUE::equals)
                .switchIfEmpty(Mono.error(AccountWithdrawalService::invalidPassword))
                .then();
    }

    private static ResponseStatusException invalidPassword() {
        return new ResponseStatusException(HttpStatus.UNAUTHORIZED, "현재 비밀번호가 올바르지 않습니다.");
    }

    private static ResponseStatusException inactiveAccount() {
        return new ResponseStatusException(HttpStatus.UNAUTHORIZED, "활성 계정을 찾을 수 없습니다.");
    }
}
