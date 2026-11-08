package com.ptssam.backendapi.domain.user.service;

import com.ptssam.backendapi.domain.user.dto.LoginRequest;
import com.ptssam.backendapi.domain.user.dto.SignUpRequest;
import com.ptssam.backendapi.domain.user.dto.SignUpResponse;
import com.ptssam.backendapi.domain.user.entity.User;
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

import java.nio.charset.StandardCharsets;

@Service
@RequiredArgsConstructor
public class UserService {

    private final UserRepository userRepository;
    private final PasswordEncoder passwordEncoder;

    private final JwtService jwtService;

    public Mono<SignUpResponse> signUp(SignUpRequest request){
        if (PasswordPolicy.exceedsBcryptLimit(request.password())) {
            return Mono.error(new ResponseStatusException(
                    HttpStatus.BAD_REQUEST,
                    "비밀번호는 UTF-8 기준 72바이트를 넘을 수 없습니다."
            ));
        }

        return userRepository.findByEmail(request.email())
                .flatMap(existingUser -> {
                    // TODO: 재가입 관련 코드. 현재는 재가입 불가로 처리
                    if(existingUser.getDeletedAt()!=null){
                        return Mono.<SignUpResponse>error(
                                new ResponseStatusException(
                                        HttpStatus.CONFLICT,
                                        "탈퇴한 회원은 현재 재가입이 불가합니다"
                                )
                        );
                    }

                    // 이메일 중복
                    return Mono.<SignUpResponse>error(
                            new ResponseStatusException(
                                    HttpStatus.CONFLICT,
                                    "현재 사용중인 이메일입니다."
                            )
                    );
                })
                .switchIfEmpty(Mono.defer(() ->
                        Mono.fromCallable(() ->
                                        passwordEncoder.encode(request.password())
                                )
                                .subscribeOn(Schedulers.boundedElastic()) // 암호화 작업은 Bound라 별도 스케쥴러로 실행
                                .flatMap(encodedPassword -> {
                                    User user = User.builder()
                                            .email(request.email())
                                            .password(encodedPassword)
                                            .name(request.name())
                                            .department(request.department())
                                            .build();

                                    return userRepository.save(user);
                                })
                                .map(savedUser ->
                                        new SignUpResponse(savedUser.getId())
                                )
                ))
                // 동시에 같은 이메일로 가입을 시도한 경우 DB UNIQUE 제약 처리
                .onErrorMap(
                        DuplicateKeyException.class,
                        error -> new ResponseStatusException(
                                HttpStatus.CONFLICT,
                                "이미 사용 중인 이메일입니다.",
                                error
                        )
                );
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


}
