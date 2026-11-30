package com.ptssam.backendapi.domain.user.repository;

import com.ptssam.backendapi.domain.user.entity.User;
import org.springframework.data.r2dbc.repository.Modifying;
import org.springframework.data.r2dbc.repository.Query;
import org.springframework.data.repository.reactive.ReactiveCrudRepository;
import org.springframework.data.repository.query.Param;
import reactor.core.publisher.Mono;

public interface UserRepository extends ReactiveCrudRepository<User, Long> {

    // 토큰 버전이 일치하는 활성 회원의 현재 역할을 조회한다.
    @Query("""
            SELECT CAST(role AS text) FROM users
            WHERE id = :id AND deleted_at IS NULL AND auth_version = :authVersion
            """)
    Mono<String> findActiveRoleByIdAndAuthVersion(@Param("id") long id, @Param("authVersion") int authVersion);

    @Query("SELECT password FROM users WHERE id = :id AND deleted_at IS NULL")
    Mono<String> findActivePasswordHash(@Param("id") long id);

    // 회원탈퇴와 비밀번호 변경이 세션 시작과 같은 사용자 행을 잠근다.
    @Query("SELECT id FROM users WHERE id = :id AND deleted_at IS NULL FOR UPDATE")
    Mono<Long> lockActiveUser(@Param("id") long id);

    @Modifying
    @Query("""
            UPDATE users
            SET password = :newHash, auth_version = auth_version + 1, updated_at = CURRENT_TIMESTAMP
            WHERE id = :id AND deleted_at IS NULL
              AND password = :verifiedHash AND auth_version = :authVersion
            """)
    Mono<Boolean> updatePassword(@Param("id") long id, @Param("authVersion") int authVersion,
                                 @Param("verifiedHash") String verifiedHash, @Param("newHash") String newHash);

    @Modifying
    @Query("""
            UPDATE users SET deleted_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP
            WHERE id = :id AND deleted_at IS NULL AND password = :passwordHash
            """)
    Mono<Boolean> softDelete(@Param("id") long id, @Param("passwordHash") String passwordHash);

    // 로그인: 탈퇴하지 않은 사용자만 조회
    Mono<User> findByEmailAndDeletedAtIsNull(String email);

    // 탈퇴한 계정의 이메일은 새 회원이 다시 사용할 수 있다.
    Mono<Boolean> existsByEmailAndDeletedAtIsNull(String email);
}
