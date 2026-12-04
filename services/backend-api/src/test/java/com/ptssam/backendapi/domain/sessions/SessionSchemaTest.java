package com.ptssam.backendapi.domain.sessions;

import com.ptssam.backendapi.domain.sessions.repository.SessionRepository;
import com.ptssam.backendapi.domain.sessions.dto.SessionConnectionConflict.Reason;
import com.ptssam.backendapi.domain.user.repository.UserRepository;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Named;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.Arguments;
import org.junit.jupiter.params.provider.MethodSource;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.TestPropertySource;
import org.springframework.transaction.ReactiveTransactionManager;
import org.springframework.transaction.reactive.TransactionalOperator;
import reactor.test.StepVerifier;
import reactor.core.publisher.Mono;

import java.time.Duration;
import java.util.stream.Stream;

import static org.assertj.core.api.Assertions.assertThat;

@SpringBootTest(properties = "spring.sql.init.data-locations=classpath:db/local/session-seed.sql")
@ActiveProfiles("local")
// local 초기화 동작을 재현하되 DB 주소는 테스트 전용으로 고정한다.
@TestPropertySource("classpath:application-test.properties")
@DisplayName("[저장소] 세션 · 스키마·로컬 테스트 데이터")
class SessionSchemaTest {

    private static final Duration TIMEOUT = Duration.ofSeconds(10);

    @Autowired UserRepository users;
    @Autowired SessionRepository sessions;
    @Autowired DatabaseClient database;
    @Autowired PasswordEncoder passwordEncoder;
    @Autowired ReactiveTransactionManager transactions;

    @ParameterizedTest(name = "{index}. {0}")
    @MethodSource("com.ptssam.backendapi.domain.sessions.SessionSchemaTest#seedAccountCases")
    @DisplayName("테스트 계정은 로그인 가능하며 각자 READY 프로젝트 하나를 소유한다")
    void seedsAccountsAndProjects(String email, long projectId) {
        var user = users.findByEmailAndDeletedAtIsNull(email).block(TIMEOUT);
        assertThat(user).isNotNull();
        assertThat(passwordEncoder.matches("Test1234!", user.getPassword())).isTrue();

        var projects = database.sql("""
                SELECT id, status::text AS status FROM projects WHERE user_id = :userId
                """)
                .bind("userId", user.getId())
                .map((row, metadata) -> new SeedProject(
                        row.get("id", Long.class), row.get("status", String.class)))
                .all()
                .collectList()
                .block(TIMEOUT);

        assertThat(projects).containsExactly(new SeedProject(projectId, "READY"));
    }

    @Test
    @DisplayName("세션 상태의 기본값은 READY다")
    void defaultsSessionToReady() {
        var status = TransactionalOperator.create(transactions).execute(transaction -> {
            // 기본값만 검증하고 테스트용 세션은 남기지 않는다.
            transaction.setRollbackOnly();
            return database.sql("""
                    INSERT INTO sessions (project_id, user_id)
                    SELECT id, user_id FROM projects WHERE id = 1
                    RETURNING status::text
                    """).mapValue(String.class).one();
        }).single();

        StepVerifier.create(status).expectNext("READY").expectComplete().verify(TIMEOUT);
    }

    @Test
    @DisplayName("존재하지 않는 프로젝트에 세션을 저장할 수 없다")
    void rejectsSessionWithoutProject() {
        var result = database.sql("""
                INSERT INTO sessions (project_id, user_id)
                SELECT -1, user_id FROM projects WHERE id = 1
                """).fetch().rowsUpdated();

        StepVerifier.create(result).expectError(DataIntegrityViolationException.class).verify(TIMEOUT);
    }

    @Test
    @DisplayName("일시정지 회차를 반복 취소해도 늦은 저장과 종료가 체크포인트나 평가를 만들지 않는다")
    void cancelsPausedSession() {
        var result = TransactionalOperator.create(transactions).execute(transaction -> {
            transaction.setRollbackOnly();
            return database.sql("""
                    INSERT INTO sessions (project_id, user_id, status)
                    SELECT id, user_id, 'IN_PROGRESS' FROM projects WHERE id = 1
                    RETURNING id, user_id
                    """).map((row, meta) -> new long[]{row.get("id", Long.class), row.get("user_id", Long.class)})
                    .one().flatMap(ids -> sessions.pause(ids[0], 1, "{}")
                            .doOnNext(saved -> assertThat(saved).isTrue())
                            .then(sessions.cancel(ids[0], ids[1]))
                            .doOnNext(cancelled -> assertThat(cancelled).isTrue())
                            .then(sessions.cancel(ids[0], ids[1]))
                            .doOnNext(cancelled -> assertThat(cancelled).isTrue())
                            .then(sessions.pause(ids[0], 1, "{}"))
                            .doOnNext(saved -> assertThat(saved).isFalse())
                            .then(sessions.endAndQueueEvaluation(ids[0]))
                            .then(database.sql("""
                                    SELECT status = 'CANCELLED'
                                      AND NOT EXISTS (SELECT 1 FROM session_checkpoints WHERE session_id = :id)
                                      AND NOT EXISTS (SELECT 1 FROM evaluation_jobs WHERE session_id = :id)
                                    FROM sessions WHERE id = :id
                                    """).bind("id", ids[0]).mapValue(Boolean.class).one()));
        }).single();
        StepVerifier.create(result).expectNext(true).expectComplete().verify(TIMEOUT);
    }

    @Test
    @DisplayName("다른 탭과 일시정지한 프로젝트를 구분하고 다른 소유자에게는 차단 정보를 공개하지 않는다")
    void identifiesOwnedConnectionConflict() {
        var result = TransactionalOperator.create(transactions).execute(transaction -> {
            transaction.setRollbackOnly();
            return database.sql("""
                    WITH other AS (
                        INSERT INTO projects (user_id, title, status)
                        SELECT user_id, '별도 프로젝트', 'READY' FROM projects WHERE id = 1 RETURNING id, user_id
                    ), target AS (
                        INSERT INTO sessions (user_id, project_id)
                        SELECT user_id, id FROM other RETURNING id
                    ), active AS (
                        INSERT INTO sessions (user_id, project_id, status)
                        SELECT user_id, id, 'IN_PROGRESS' FROM projects WHERE id = 1 RETURNING id, user_id
                    )
                    SELECT active.id, active.user_id, target.id AS target FROM active, target
                    """).map((row, meta) -> new long[]{row.get("id", Long.class), row.get("user_id", Long.class),
                            row.get("target", Long.class)}).one().flatMap(ids ->
                    sessions.findConnectionConflict(ids[0], ids[1], 0)
                            .doOnNext(detail -> assertThat(detail.reason()).isEqualTo(Reason.SAME_SESSION_IN_USE))
                            .switchIfEmpty(Mono.error(new AssertionError("동일 회차 누락")))
                            .then(sessions.findConnectionConflict(ids[2], ids[1], 0))
                            .doOnNext(detail -> {
                                assertThat(detail.reason()).isEqualTo(Reason.OTHER_SESSION_IN_USE);
                                assertThat(detail.projectTitle()).isEqualTo("세션 테스트 프로젝트 1");
                                assertThat(detail.projectId()).isEqualTo("1");
                                assertThat(detail.sessionId()).isEqualTo(Long.toString(ids[0]));
                            })
                            .switchIfEmpty(Mono.error(new AssertionError("다른 활성 회차 누락")))
                            .then(sessions.pause(ids[0], 1, "{}"))
                            .then(sessions.findConnectionConflict(ids[2], ids[1], 0).hasElement())
                            .doOnNext(blocked -> assertThat(blocked).isFalse())
                            .then(sessions.findConnectionConflict(ids[2], -1, 0).hasElement()));
        }).single();
        StepVerifier.create(result).expectNext(false).expectComplete().verify(TIMEOUT);
    }

    private record SeedProject(long id, String status) {}

    static Stream<Arguments> seedAccountCases() {
        return Stream.of(
                Arguments.of(Named.of("첫 번째 테스트 계정", "session01@example.invalid"), 1L),
                Arguments.of(Named.of("두 번째 테스트 계정", "session02@example.invalid"), 2L));
    }
}
