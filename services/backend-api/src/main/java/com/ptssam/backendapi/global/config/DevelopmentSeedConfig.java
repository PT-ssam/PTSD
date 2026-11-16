package com.ptssam.backendapi.global.config;

import com.ptssam.backendapi.domain.user.service.PasswordPolicy;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.ApplicationRunner;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.boot.sql.init.dependency.DependsOnDatabaseInitialization;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.Profile;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.transaction.ReactiveTransactionManager;
import org.springframework.transaction.reactive.TransactionalOperator;
import reactor.core.publisher.Mono;
import reactor.core.scheduler.Schedulers;

@Configuration(proxyBeanMethods = false)
@Profile("(local | dev) & !test & !prod")
@ConditionalOnProperty(prefix = "app.dev-seed", name = "enabled", havingValue = "true")
public class DevelopmentSeedConfig {
    private final DatabaseClient database;
    private final TransactionalOperator transaction;
    private final PasswordEncoder encoder;
    private final String password;
    private final String adminPassword;

    public DevelopmentSeedConfig(DatabaseClient database, ReactiveTransactionManager transactionManager,
                                 PasswordEncoder encoder,
                                 @Value("${app.dev-seed.password:}") String password,
                                 @Value("${app.dev-seed.admin-password:}") String adminPassword) {
        this.database = database;
        this.transaction = TransactionalOperator.create(transactionManager);
        this.encoder = encoder;
        this.password = password;
        this.adminPassword = adminPassword;
    }

    @Bean
    @DependsOnDatabaseInitialization
    ApplicationRunner developmentSeedRunner() {
        // SQL 초기화가 끝난 시작 스레드에서만 완료를 기다린다.
        return args -> seed().block();
    }

    public Mono<Void> seed() {
        return Mono.defer(() -> {
            validatePassword(password, "app.dev-seed.password");
            validatePassword(adminPassword, "app.dev-seed.admin-password");
            return insertAccount("user1@ptsd.demo", "세션 테스트 1", "USER", password,
                    "세션 테스트 프로젝트 1")
                    .then(insertAccount("user2@ptsd.demo", "세션 테스트 2", "USER", password,
                            "세션 테스트 프로젝트 2"))
                    .then(insertAccount("user3@ptsd.demo", "세션 테스트 3", "USER", password,
                            "세션 테스트 프로젝트 3"))
                    .then(insertAccount("admin1@ptsd.demo", "개발 관리자", "ADMIN", adminPassword, null))
                    .as(transaction::transactional);
        });
    }

    private Mono<Void> insertAccount(String email, String name, String role, String rawPassword, String title) {
        return Mono.fromCallable(() -> encoder.encode(rawPassword))
                .subscribeOn(Schedulers.boundedElastic())
                .flatMap(hash -> database.sql("""
                        INSERT INTO users (email, password, name, role)
                        VALUES (:email, :password, :name, CAST(:role AS user_role))
                        ON CONFLICT (email) WHERE deleted_at IS NULL DO NOTHING RETURNING id
                        """).bind("email", email).bind("password", hash).bind("name", name).bind("role", role)
                        .mapValue(Long.class).one())
                // 기존 계정은 반환된 ID가 없으므로 프로젝트도 추가하지 않는다.
                .flatMap(id -> title == null ? Mono.<Void>empty() : database.sql("""
                        INSERT INTO projects (user_id, title, status) VALUES (:id, :title, 'READY')
                        """).bind("id", id).bind("title", title).then())
                .then();
    }

    private static void validatePassword(String value, String property) {
        if (value == null || value.isBlank() || value.length() < 8 || PasswordPolicy.exceedsBcryptLimit(value)) {
            throw new IllegalArgumentException(property + ": 비밀번호는 공백만으로 구성할 수 없으며 8자 이상, UTF-8 72바이트 이하여야 합니다.");
        }
    }
}
