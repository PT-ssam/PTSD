package com.ptssam.backendapi.domain.user.service;

import com.ptssam.backendapi.domain.user.dto.LoginRequest;
import com.ptssam.backendapi.domain.user.dto.SignUpRequest;
import com.ptssam.backendapi.domain.user.dto.SignUpResponse;
import com.ptssam.backendapi.domain.user.dto.UserProfileResponse;
import com.ptssam.backendapi.domain.user.entity.User;
import com.ptssam.backendapi.domain.user.repository.UserProfileRepository;
import com.ptssam.backendapi.domain.user.repository.UserRepository;
import com.ptssam.backendapi.global.security.JwtService;
import lombok.RequiredArgsConstructor;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.http.HttpStatus;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.stereotype.Service;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Mono;
import reactor.core.scheduler.Schedulers;

@Service
@RequiredArgsConstructor
public class UserService {

    private final UserRepository userRepository;
    private final UserProfileRepository userProfileRepository;
    private final PasswordEncoder passwordEncoder;

    private final JwtService jwtService;

    // 로그인한 사용자의 프로필에 필요한 항목만 조회한다.
    public Mono<UserProfileResponse> getProfile(long userId) {
        return userProfileRepository.findActiveProfileById(userId)
                .switchIfEmpty(Mono.error(this::inactiveAccount));
    }

    // 활성 계정의 이름과 수정 시각을 갱신하고 변경된 프로필을 반환한다.
    public Mono<UserProfileResponse> updateName(long userId, String name) {
        return userProfileRepository.updateActiveName(userId, name)
                .switchIfEmpty(Mono.error(this::inactiveAccount));
    }

    public Mono<SignUpResponse> signUp(SignUpRequest request){
        if (PasswordPolicy.exceedsBcryptLimit(request.password())) {
            return Mono.error(new ResponseStatusException(
                    HttpStatus.BAD_REQUEST,
                    "비밀번호는 UTF-8 기준 72바이트를 넘을 수 없습니다."
            ));
        }
        return userRepository.existsByEmailAndDeletedAtIsNull(request.email())
                .flatMap(inUse -> {
                    if (inUse) {
                        return Mono.error(new ResponseStatusException(HttpStatus.CONFLICT, "현재 사용중인 이메일입니다."));
                    }
                    return saveNewUser(request, null)
                            .map(savedUser -> new SignUpResponse(savedUser.getId()));
                })
                // 동시에 가입 요청이 들어오면 DB 인덱스가 활성 계정 한 건만 허용한다.
                .onErrorMap(
                        DuplicateKeyException.class,
                        error -> new ResponseStatusException(HttpStatus.CONFLICT, "현재 사용중인 이메일입니다.", error)
                );
    }

    /*
    회사, 부서, 직책 추가시 사용할 코드
    소속 입력 활성화 시 UserProfileRepository의 가입용 조회 두 개와 함께 복원한다.



        public Mono<SignUpResponse> signUp(SignUpRequest request){
        if ((request.departmentId() != null && request.companyId() == null)
                || (request.jobPositionId() != null && request.departmentId() == null)) {
            return Mono.error(new ResponseStatusException(
                    HttpStatus.BAD_REQUEST, "소속은 회사, 부서, 직책 순서로 지정해야 합니다."));
        }
        if (PasswordPolicy.exceedsBcryptLimit(request.password())) {
        return Mono.error(new ResponseStatusException(
                HttpStatus.BAD_REQUEST,
                "비밀번호는 UTF-8 기준 72바이트를 넘을 수 없습니다."
        ));
    }

        return userRepository.existsByEmailAndDeletedAtIsNull(request.email())
                .flatMap(inUse -> {
        if (inUse) {
            return Mono.error(new ResponseStatusException(HttpStatus.CONFLICT, "현재 사용중인 이메일입니다."));
        }

                    회사,직책,부서 쓸때 사용하기용
                    return resolveSignUpPosition(request)
                            .map(java.util.Optional::of)
                            .defaultIfEmpty(java.util.Optional.empty())
                            .flatMap(position -> saveNewUser(request, position.orElse(null)))
                            .map(savedUser -> new SignUpResponse(savedUser.getId()));
        return saveNewUser(request, null)
                .map(savedUser -> new SignUpResponse(savedUser.getId()));
    })
            // 동시에 가입 요청이 들어오면 DB 인덱스가 활성 계정 한 건만 허용한다.
            .onErrorMap(
            DuplicateKeyException.class,
            error -> new ResponseStatusException(HttpStatus.CONFLICT, "현재 사용중인 이메일입니다.", error)
                );
}
    // 지정된 소속의 관계를 검증하고, 직책을 생략하면 미지정 직책 ID를 사용한다.
    private Mono<Long> resolveSignUpPosition(SignUpRequest request) {
        if (request.companyId() == null) {
            return Mono.empty();
        }
        if (request.departmentId() != null) {
            return userProfileRepository.findDepartmentPositionId(
                            request.companyId(), request.departmentId(), request.jobPositionId())
                    .switchIfEmpty(Mono.error(() -> new ResponseStatusException(
                            HttpStatus.BAD_REQUEST, "회사, 부서, 직책의 소속이 일치하지 않습니다.")));
        }
        return userProfileRepository.findCompanyOnlyPositionId(request.companyId())
                .switchIfEmpty(Mono.error(() -> new ResponseStatusException(
                        HttpStatus.BAD_REQUEST, "선택할 수 없는 회사입니다.")));
    }
    */

    // BCrypt는 별도 스케줄러에서 실행하고, 검증된 소속 ID와 함께 회원을 저장한다.
    private Mono<User> saveNewUser(SignUpRequest request, Long jobPositionId) {
        return Mono.fromCallable(() -> passwordEncoder.encode(request.password()))
                .subscribeOn(Schedulers.boundedElastic())
                .flatMap(encodedPassword -> userRepository.save(User.builder()
                        .email(request.email())
                        .password(encodedPassword)
                        .name(request.name())
                        .jobPositionId(jobPositionId)
                        .build()));
    }

    // 인증
    public Mono<User> authenticate(LoginRequest request){
        if (PasswordPolicy.exceedsBcryptLimit(request.password())) {
            return Mono.error(invalidCredentials());
        }

        return userRepository.findByEmailAndDeletedAtIsNull(request.email())
                .switchIfEmpty(Mono.error(invalidCredentials()))
                .flatMap(user ->
                        Mono.fromCallable(()->
                                passwordEncoder.matches(
                                        request.password(),
                                        user.getPassword()
                                )
                        )
                                .subscribeOn(Schedulers.boundedElastic())
                                .flatMap(matches->{
                                    if(!matches){
                                        return Mono.error(invalidCredentials());
                                    }
                                    return Mono.just(user);
                                })
                );
    }


    private ResponseStatusException invalidCredentials() {
        return new ResponseStatusException(
                HttpStatus.UNAUTHORIZED,
                "이메일 또는 비밀번호가 올바르지 않습니다."
        );
    }

    private ResponseStatusException inactiveAccount() {
        return new ResponseStatusException(HttpStatus.UNAUTHORIZED, "활성 계정을 찾을 수 없습니다.");
    }

}
