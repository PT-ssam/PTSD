package com.ptssam.backendapi.domain.user.repository;

import com.ptssam.backendapi.domain.user.entity.User;
import org.springframework.data.r2dbc.repository.Query;
import org.springframework.data.repository.reactive.ReactiveCrudRepository;
import org.springframework.data.repository.query.Param;
import reactor.core.publisher.Mono;

public interface UserRepository extends ReactiveCrudRepository<User, Long> {

    // 토큰 인증 시 활성 회원의 현재 역할만 조회한다.
    @Query("SELECT CAST(role AS text) FROM users WHERE id = :id AND deleted_at IS NULL")
    Mono<String> findActiveRoleById(@Param("id") long id);

    // 로그인: 탈퇴하지 않은 사용자만 조회
    Mono<User> findByEmailAndDeletedAtIsNull(String email);

    // 가입: 탈퇴한 사용자를 포함해 이메일 사용 여부 확인
    Mono<Boolean> existsByEmail(String email);

    // 가입 요청 시 기존 계정의 탈퇴 여부 확인
    Mono<User> findByEmail(String email);
}
