package com.ptssam.backendapi.domain.projects;

import com.ptssam.backendapi.domain.projects.controller.ProjectController;
import com.ptssam.backendapi.domain.projects.dto.UpdateProjectRequest;
import com.ptssam.backendapi.domain.user.controller.UserController;
import com.ptssam.backendapi.domain.user.dto.WithdrawAccountRequest;
import com.ptssam.backendapi.domain.user.entity.User;
import com.ptssam.backendapi.domain.user.repository.UserRepository;
import com.ptssam.backendapi.global.security.JwtService;
import com.ptssam.backendapi.support.TestHttp;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.http.HttpMethod;
import org.springframework.http.HttpStatus;
import org.springframework.http.HttpStatusCode;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.TestPropertySource;
import org.springframework.test.web.reactive.server.WebTestClient;
import org.springframework.transaction.ReactiveTransactionManager;
import org.springframework.transaction.reactive.TransactionalOperator;
import reactor.core.publisher.Mono;
import reactor.core.publisher.Sinks;
import reactor.core.scheduler.Schedulers;
import tools.jackson.databind.ObjectMapper;

import java.time.Duration;
import java.time.OffsetDateTime;
import java.util.Map;
import java.util.UUID;

import static org.assertj.core.api.Assertions.assertThat;

@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT)
@ActiveProfiles({"local", "test"})
@TestPropertySource("classpath:application-test.properties")
@DisplayName("[API] 프로젝트 수정·복구와 회원 탈퇴 경합")
class ProjectPatchWithdrawalIntegrationTest {
    private static final Duration WAIT = Duration.ofSeconds(10);
    private static final String PASSWORD = "Test1234!";
    private static final String ORIGINAL = "수정 전";
    private static final String CHANGED = "수정 후";

    @LocalServerPort int port;
    @Autowired DatabaseClient db;
    @Autowired UserRepository users;
    @Autowired PasswordEncoder passwords;
    @Autowired JwtService jwt;
    @Autowired ObjectMapper mapper;
    @Autowired ProjectController projects;
    @Autowired UserController accounts;
    @Autowired ReactiveTransactionManager transactionManager;

    private Long owner;
    private Long project;
    private WebTestClient http;

    @BeforeEach
    void createOwnerAndProject() {
        http = TestHttp.client(port, WAIT);
        owner = users.save(User.builder().email(UUID.randomUUID() + "@example.invalid")
                .name("경합 테스트").password(passwords.encode(PASSWORD)).build()).block(WAIT).getId();
        project = db.sql("INSERT INTO projects (user_id, title) VALUES (:owner, :title) RETURNING id")
                .bind("owner", owner).bind("title", ORIGINAL).mapValue(Long.class).one().block(WAIT);
    }

    @AfterEach
    void removeFixtures() {
        if (project != null) {
            db.sql("DELETE FROM projects WHERE id = :id").bind("id", project).then().block(WAIT);
        }
        if (owner != null) {
            users.deleteById(owner).block(WAIT);
        }
    }

    @Test
    @DisplayName("탈퇴가 먼저 커밋되면 이미 인증된 수정 요청은 404이고 원래 제목이 유지된다")
    void withdrawalCommitsBeforePatch() {
        var withdrawal = accounts.withdrawMe(owner, new WithdrawAccountRequest(PASSWORD));
        var patch = request(HttpMethod.PATCH, "/api/project/" + project, Map.of("title", CHANGED));
        assertOrdering(withdrawal.map(ResponseEntity::getStatusCode), patch,
                HttpStatus.NO_CONTENT, HttpStatus.NOT_FOUND);
        assertWithdrawnWithTitle(ORIGINAL);
    }

    @Test
    @DisplayName("수정이 먼저 커밋되면 200이고 대기하던 탈퇴도 204로 끝나며 수정한 제목이 유지된다")
    void patchCommitsBeforeWithdrawal() {
        var patch = projects.update(owner, project, new UpdateProjectRequest(CHANGED, false, null));
        var withdrawal = request(HttpMethod.DELETE, "/api/user/me", Map.of("currentPassword", PASSWORD));
        assertOrdering(patch.map(ResponseEntity::getStatusCode), withdrawal,
                HttpStatus.OK, HttpStatus.NO_CONTENT);
        assertWithdrawnWithTitle(CHANGED);
    }

    @Test
    @DisplayName("탈퇴가 먼저 커밋되면 이미 인증된 복구 요청은 404이고 프로젝트 삭제 시각이 유지된다")
    void withdrawalCommitsBeforeRestore() {
        OffsetDateTime deletedAt = OffsetDateTime.parse("2026-11-23T10:05:00Z");
        db.sql("UPDATE projects SET deleted_at = :at WHERE id = :id")
                .bind("id", project).bind("at", deletedAt).then().block(WAIT);

        var withdrawal = accounts.withdrawMe(owner, new WithdrawAccountRequest(PASSWORD));
        var restore = request(HttpMethod.POST, "/api/project/" + project + "/restore", null);
        assertOrdering(withdrawal.map(ResponseEntity::getStatusCode), restore,
                HttpStatus.NO_CONTENT, HttpStatus.NOT_FOUND);

        assertThat(users.findById(owner).block(WAIT).getDeletedAt()).isNotNull();
        assertThat(db.sql("SELECT deleted_at FROM projects WHERE id = :id")
                .bind("id", project).mapValue(OffsetDateTime.class).one().block(WAIT)).isEqualTo(deletedAt);
    }

    private void assertOrdering(Mono<HttpStatusCode> first, Mono<HttpStatusCode> second,
                                HttpStatus firstStatus, HttpStatus secondStatus) {
        var holder = Sinks.<Integer>one();
        var release = Sinks.<Void>one();
        var tx = TransactionalOperator.create(transactionManager);
        // 첫 컨트롤러가 실제 갱신을 마친 뒤, 같은 연결의 PID를 알리고 커밋 직전에 멈춘다.
        var holding = tx.transactional(first.flatMap(status ->
                db.sql("SELECT pg_backend_pid()").mapValue(Integer.class).one().flatMap(pid -> {
                    holder.tryEmitValue(pid);
                    return release.asMono().thenReturn(status);
                })));
        var contending = holder.asMono().then(second);
        // 이 테스트의 트랜잭션이 실제로 다른 연결을 막았을 때만 커밋을 허용한다.
        var observe = holder.asMono().flatMap(pid -> db.sql("""
                        SELECT EXISTS (SELECT 1 FROM pg_stat_activity
                            WHERE datname = current_database() AND wait_event_type = 'Lock'
                              AND :pid = ANY(pg_blocking_pids(pid)))
                        """).bind("pid", pid).mapValue(Boolean.class).one()
                .filter(Boolean.TRUE::equals).repeatWhenEmpty(attempts -> attempts)
                .timeout(WAIT).doOnNext(locked -> release.tryEmitEmpty()));

        var result = Mono.zip(holding, contending, observe)
                .doFinally(signal -> release.tryEmitEmpty()).block(WAIT.plusSeconds(2));
        assertThat(result.getT1()).isEqualTo(firstStatus);
        assertThat(result.getT2()).isEqualTo(secondStatus);
    }

    private Mono<HttpStatusCode> request(HttpMethod method, String path, Map<String, String> body) {
        var csrf = http.get().uri("/api/user/csrf").exchange().expectStatus().isOk().expectBody().returnResult();
        var data = mapper.readTree(csrf.getResponseBody()).path("data");
        var request = http.method(method).uri(path)
                .headers(headers -> headers.setBearerAuth(jwt.createAccessToken(owner, 0)))
                .cookie("XSRF-TOKEN", csrf.getResponseCookies().getFirst("XSRF-TOKEN").getValue())
                .header(data.path("headerName").asString(), data.path("token").asString());
        var prepared = body == null ? request : request.contentType(MediaType.APPLICATION_JSON).bodyValue(body);
        return Mono.fromCallable(() -> prepared.exchange().expectBody().returnResult().getStatus())
                .subscribeOn(Schedulers.boundedElastic());
    }

    private void assertWithdrawnWithTitle(String title) {
        assertThat(users.findById(owner).block(WAIT).getDeletedAt()).isNotNull();
        assertThat(db.sql("SELECT title FROM projects WHERE id = :id AND user_id = :owner AND deleted_at IS NULL")
                .bind("id", project).bind("owner", owner).mapValue(String.class).one().block(WAIT)).isEqualTo(title);
    }
}
