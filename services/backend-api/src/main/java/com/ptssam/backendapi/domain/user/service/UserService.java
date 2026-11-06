package com.ptssam.backendapi.domain.user.service;

import com.ptssam.backendapi.domain.user.dto.SignUpRequest;
import com.ptssam.backendapi.domain.user.dto.SignUpResponse;
import com.ptssam.backendapi.domain.user.entity.User;
import com.ptssam.backendapi.domain.user.repository.UserRepository;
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

    public Mono<SignUpResponse> signUp(SignUpRequest request){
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
}
