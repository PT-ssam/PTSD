package com.ptssam.backendapi.domain.user.service;

import com.ptssam.backendapi.domain.sessions.repository.SessionRepository;
import com.ptssam.backendapi.domain.user.dto.ChangePasswordRequest;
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
public class PasswordChangeService {

    private final UserRepository users;
    private final SessionRepository sessions;
    private final PasswordEncoder passwordEncoder;
    private final TransactionalOperator transactions;

    public PasswordChangeService(UserRepository users, SessionRepository sessions,
                                 PasswordEncoder passwordEncoder, ReactiveTransactionManager transactionManager) {
        this.users = users;
        this.sessions = sessions;
        this.passwordEncoder = passwordEncoder;
        var definition = new DefaultTransactionDefinition();
        definition.setIsolationLevel(TransactionDefinition.ISOLATION_READ_COMMITTED);
        this.transactions = TransactionalOperator.create(transactionManager, definition);
    }

    // 기존 비밀번호를 확인한 뒤, 새 해시와 인증 버전을 같은 UPDATE에서 저장한다.
    public Mono<Void> changePassword(long userId, int authVersion, ChangePasswordRequest request) {
        if (PasswordPolicy.exceedsBcryptLimit(request.currentPassword())) {
            return Mono.error(invalidPassword());
        }
        if (PasswordPolicy.exceedsBcryptLimit(request.newPassword())) {
            return Mono.error(new ResponseStatusException(
                    HttpStatus.BAD_REQUEST, "새 비밀번호는 UTF-8 기준 72바이트를 넘을 수 없습니다."));
        }

        return users.findActivePasswordHash(userId)
                .switchIfEmpty(Mono.error(invalidPassword()))
                .flatMap(verifiedHash -> Mono.fromCallable(() -> verifyAndEncode(request, verifiedHash))
                        .subscribeOn(Schedulers.boundedElastic())
                        .flatMap(newHash -> transactions.transactional(
                                updatePassword(userId, authVersion, verifiedHash, newHash))));
    }

    // BCrypt 비교와 해시 생성은 사용자 행을 잠그기 전에 이벤트 루프 밖에서 끝낸다.
    private String verifyAndEncode(ChangePasswordRequest request, String hash) {
        if (!passwordEncoder.matches(request.currentPassword(), hash)) {
            throw invalidPassword();
        }
        if (request.currentPassword().equals(request.newPassword())) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "현재 비밀번호와 다른 비밀번호를 사용해 주세요.");
        }
        return passwordEncoder.encode(request.newPassword());
    }

    // 세션 시작과 같은 사용자 잠금을 획득한 다음, 진행 중인 세션과 인증 버전을 확인한다.
    private Mono<Void> updatePassword(long userId, int authVersion, String verifiedHash, String newHash) {
        return users.lockActiveUser(userId)
                .switchIfEmpty(Mono.error(PasswordChangeService::accountChanged))
                .flatMap(sessions::hasInProgress)
                .flatMap(inProgress -> inProgress
                        ? Mono.error(new ResponseStatusException(
                                HttpStatus.CONFLICT, "진행 중인 세션을 종료한 뒤 비밀번호를 변경할 수 있습니다."))
                        : users.updatePassword(userId, authVersion, verifiedHash, newHash))
                .filter(Boolean.TRUE::equals)
                .switchIfEmpty(Mono.error(PasswordChangeService::accountChanged))
                .then();
    }

    private static ResponseStatusException invalidPassword() {
        return new ResponseStatusException(HttpStatus.UNAUTHORIZED, "현재 비밀번호가 올바르지 않습니다.");
    }

    private static ResponseStatusException accountChanged() {
        return new ResponseStatusException(HttpStatus.CONFLICT, "계정 인증 정보가 변경됐습니다. 다시 로그인해 주세요.");
    }
}
