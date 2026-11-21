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
                        RETURNING id
                        """).bind("id", id).bind("title", title).mapValue(Long.class).one()
                        .flatMap(this::seedInitialSet))
                .then();
    }

    private Mono<Void> seedInitialSet(long projectId) {
        // 신규 프로젝트 경로에서만 개발용 선택지를 확보한다. 기존 선택지는 덮어쓰지 않는다.
        return database.sql("""
                        INSERT INTO persona_positions (code, name) VALUES ('DEV_SEED', '심사위원')
                        ON CONFLICT (code) DO NOTHING
                        """).then()
                .then(database.sql("""
                        INSERT INTO persona_genders (code, name) VALUES ('DEV_SEED', '미지정')
                        ON CONFLICT (code) DO NOTHING
                        """).then())
                .then(database.sql("""
                        INSERT INTO persona_affinities (code, name) VALUES ('DEV_SEED', '중립')
                        ON CONFLICT (code) DO NOTHING
                        """).then())
                .then(database.sql("""
                        INSERT INTO persona_sets (project_id) VALUES (:project) RETURNING persona_set_id
                        """).bind("project", projectId).mapValue(Long.class).one())
                .flatMap(setId -> populateInitialSet(projectId, setId));
    }

    private Mono<Void> populateInitialSet(long projectId, long setId) {
        // 생성한 위원 ID로만 질문과 구성원을 연결한다. 작업은 처음부터 성공 상태로 기록한다.
        return database.sql("""
                WITH seeded AS (
                    INSERT INTO personas (project_id, name, persona_position_id, persona_field_id,
                                          persona_gender_id, persona_affinity_id, prompt)
                    SELECT :project, f.name || ' 심사위원', p.persona_position_id, f.persona_field_id,
                           g.persona_gender_id, a.persona_affinity_id,
                           f.name || ' 분야 심사위원으로서 발표자가 제시한 근거와 실행 가능성을 평가하세요.'
                    FROM persona_fields f
                    JOIN persona_positions p ON p.code = 'DEV_SEED' AND p.is_active
                    JOIN persona_genders g ON g.code = 'DEV_SEED' AND g.is_active
                    JOIN persona_affinities a ON a.code = 'DEV_SEED' AND a.is_active
                    WHERE f.required_for_initial AND f.is_active
                    RETURNING persona_id, persona_field_id, name
                ), members AS (
                    INSERT INTO persona_set_members (persona_set_id, persona_id, display_order)
                    SELECT :set, persona_id, row_number() OVER (ORDER BY persona_field_id) - 1 FROM seeded
                    RETURNING persona_id
                ), questions_added AS (
                    INSERT INTO questions (persona_id, question_text)
                    SELECT persona_id, name || '에게 제안의 핵심 위험과 대응 계획을 설명해 주시겠습니까?'
                    FROM seeded
                ), completed_job AS (
                    INSERT INTO persona_generation_jobs (persona_set_id, status, completed_at, base_prompt_version)
                    VALUES (:set, 'SUCCEEDED', CURRENT_TIMESTAMP, 'dev-seed-v1')
                )
                UPDATE projects SET initial_persona_set_id = :set
                WHERE id = :project AND (SELECT count(*) FROM members) = 5
                  AND (SELECT count(*) FROM persona_fields WHERE required_for_initial) = 5
                """).bind("project", projectId).bind("set", setId).fetch().rowsUpdated()
                .flatMap(count -> count == 1 ? Mono.empty()
                        : Mono.error(new IllegalStateException("개발 시드에 활성 선택지와 최초 필수 분야 5개가 필요합니다.")));
    }

    private static void validatePassword(String value, String property) {
        if (value == null || value.isBlank() || value.length() < 8 || PasswordPolicy.exceedsBcryptLimit(value)) {
            throw new IllegalArgumentException(property + ": 비밀번호는 공백만으로 구성할 수 없으며 8자 이상, UTF-8 72바이트 이하여야 합니다.");
        }
    }
}
