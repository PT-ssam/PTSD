package com.ptssam.backendapi.domain.notifications;

import com.ptssam.backendapi.global.security.JwtService;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.DisplayName;
import org.mockito.ArgumentCaptor;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.context.ApplicationContext;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.TestPropertySource;
import org.springframework.test.context.bean.override.mockito.MockitoBean;
import org.springframework.test.web.reactive.server.WebTestClient;
import org.springframework.transaction.ReactiveTransactionManager;
import org.springframework.transaction.reactive.TransactionalOperator;
import reactor.core.publisher.Mono;
import tools.jackson.databind.ObjectMapper;

import java.time.Duration;

import static org.assertj.core.api.Assertions.*;
import static org.mockito.Mockito.*;
import static org.springframework.security.test.web.reactive.server.SecurityMockServerConfigurers.*;

@SpringBootTest(properties = "spring.sql.init.data-locations=classpath:db/local/session-seed.sql")
@ActiveProfiles({"local", "test"})
@TestPropertySource("classpath:application-test.properties")
@DisplayName("[알림] 저장 · 조회 · 읽음 처리")
class NotificationIntegrationTest {
    private static final Duration TIMEOUT = Duration.ofSeconds(10);
    @Autowired NotificationService service;
    @Autowired DatabaseClient db;
    @Autowired ReactiveTransactionManager txManager;
    @Autowired JwtService jwt;
    @Autowired ObjectMapper mapper;
    @Autowired ApplicationContext context;
    @MockitoBean NotificationStreamPublisher publisher;
    TransactionalOperator tx;
    WebTestClient client;

    @BeforeEach
    void setUp() {
        tx = TransactionalOperator.create(txManager);
        client = WebTestClient.bindToApplicationContext(context).apply(springSecurity()).build();
        db.sql("DELETE FROM user_notifications").fetch().rowsUpdated().block(TIMEOUT);
        when(publisher.publish(anyLong(), anyString())).thenReturn(Mono.empty());
    }

    private Mono<Void> record(long owner, String key) {
        return service.record(owner, "PROJECT_READY", owner, null, null, key);
    }

    private NotificationService.Page page(long owner) {
        return service.list(owner, true, null, 50).block(TIMEOUT);
    }

    @Test
    @DisplayName("없거나 다른 프로젝트·사용자에 속한 회차는 알림을 남기지 않고 같은 키로 올바른 회차를 재시도할 수 있다")
    void rejectsUnrelatedSessionWithoutConsumingKey() {
        long valid = createSession(1, 1);
        long projectId = db.sql("INSERT INTO projects (user_id,title) VALUES (1,'알림 검증') RETURNING id")
                .mapValue(Long.class).one().block(TIMEOUT);
        long differentProject = createSession(projectId, 1);
        long otherUser = createSession(1, 2);
        for (long invalid : new long[]{Long.MAX_VALUE, differentProject, otherUser}) {
            var event = service.record(1, "SESSION_REPORT_READY", 1, invalid, null, "session-result");
            assertThatThrownBy(() -> tx.transactional(event).block(TIMEOUT))
                    .isInstanceOf(IllegalArgumentException.class);
        }
        assertThat(page(1).unreadCount()).isZero();
        verifyNoInteractions(publisher);
        tx.transactional(service.record(1, "SESSION_REPORT_READY", 1, valid, null, "session-result")).block(TIMEOUT);
        assertThat(page(1).items()).extracting(NotificationItem::sessionId).containsExactly(Long.toString(valid));
    }

    private long createSession(long projectId, long userId) {
        return db.sql("INSERT INTO sessions (project_id,user_id) VALUES (:project,:owner) RETURNING id")
                .bind("project", projectId).bind("owner", userId).mapValue(Long.class).one().block(TIMEOUT);
    }

    @Test
    @DisplayName("프로젝트가 없는 계정 알림도 수신자만 조회하고 읽을 수 있다")
    void readsAccountNotificationWithoutProject() {
        db.sql("INSERT INTO user_notifications (user_id, type, event_key) VALUES (1, 'ACCOUNT_NOTICE', 'notice:1')")
                .fetch().rowsUpdated().block(TIMEOUT);
        var item = page(1).items().getFirst();
        assertThat(item.projectId()).isNull();
        assertThat(page(1).unreadCount()).isOne();
        assertThat(page(2).items()).isEmpty();
        service.read(1, Long.parseLong(item.notificationId())).block(TIMEOUT);
        assertThat(page(1).unreadCount()).isZero();
    }

    @Test
    @DisplayName("커밋 후 목록과 동일한 알림을 한 번 발행하고 롤백하면 저장·발행하지 않는다")
    void publishesTheListDtoOnceAfterCommitAndSkipsRolledBackEvents() {
        var rollback = record(1, "aborted").then(Mono.error(new IllegalStateException("rollback")));
        assertThatThrownBy(() -> tx.transactional(rollback).block(TIMEOUT)).hasMessage("rollback");
        verifyNoInteractions(publisher);
        assertThat(page(1).items()).isEmpty();

        long sessionId = db.sql("INSERT INTO sessions (project_id,user_id,started_at) VALUES (1,1,now()) RETURNING id")
                .mapValue(Long.class).one().block(TIMEOUT);
        var event = service.record(1, "REPORT_READY", 1, sessionId, null, "finished");
        tx.transactional(event.then(event).then(Mono.fromRunnable(() -> verifyNoInteractions(publisher))))
                .block(TIMEOUT);
        var payload = ArgumentCaptor.forClass(String.class);
        verify(publisher).publish(eq(1L), payload.capture());
        var item = page(1).items().getFirst();
        assertThat(payload.getValue()).isEqualTo(mapper.writeValueAsString(item));
        assertThat(item.projectTitle()).isEqualTo("세션 테스트 프로젝트 1");
        assertThat(item.sessionMode()).isEqualTo("PRACTICE");
        assertThat(item.sessionSeq()).isEqualTo(1);
    }

    @Test
    @DisplayName("발행 응답이 지연되어도 제한 시간 안에 완료하고 저장한 알림을 조회할 수 있다")
    void stalledPublisherCompletesWithinDeadlineAndLeavesCommittedNotificationReadable() {
        when(publisher.publish(anyLong(), anyString())).thenReturn(Mono.never());
        tx.transactional(record(1, "slow-delivery")).block(TIMEOUT);
        assertThat(page(1).unreadCount()).isOne();
    }

    @Test
    @DisplayName("삭제한 프로젝트의 알림을 숨기고 복구하면 기존 알림만 다시 표시한다")
    void deletedProjectsHideExistingAlertsAndCannotGenerateNewOnes() {
        tx.transactional(record(1, "visible")).block(TIMEOUT);
        String id = page(1).items().getFirst().notificationId();
        db.sql("UPDATE projects SET deleted_at = now() WHERE id = 1").fetch().rowsUpdated().block(TIMEOUT);
        try {
            tx.transactional(record(1, "hidden")).block(TIMEOUT);
            assertThat(page(1).items()).isEmpty();
            assertThat(page(1).unreadCount()).isZero();
            service.readAll(1).block(TIMEOUT);
        } finally {
            db.sql("UPDATE projects SET deleted_at = NULL WHERE id = 1").fetch().rowsUpdated().block(TIMEOUT);
        }
        assertThat(page(1).items()).extracting(NotificationItem::notificationId).containsExactly(id);
        assertThat(page(1).unreadCount()).isOne();
        verify(publisher, times(1)).publish(eq(1L), anyString());
    }

    @Test
    @DisplayName("JWT와 CSRF를 검증하고 본인 알림만 페이지 조회하거나 읽음 처리한다")
    void jwtScopesPaginationAndIdempotentReadOperations() {
        tx.transactional(record(1, "a").then(record(1, "b")).then(record(2, "a"))).block(TIMEOUT);
        String token = jwt.createAccessToken(1L, 0);
        String foreignId = page(2).items().getFirst().notificationId();
        String latest = page(1).items().getFirst().notificationId();
        client.get().uri("/notifications").exchange().expectStatus().isUnauthorized();
        client.get().uri("/notifications?limit=51").headers(h -> h.setBearerAuth(token))
                .exchange().expectStatus().isBadRequest();
        client.get().uri("/notifications?unread=true&limit=1").headers(h -> h.setBearerAuth(token))
                .exchange().expectStatus().isOk().expectBody()
                .jsonPath("$.data.items.length()").isEqualTo(1)
                .jsonPath("$.data.nextCursor").isEqualTo(latest)
                .jsonPath("$.data.unreadCount").isEqualTo(2);
        client.get().uri("/notifications?cursor=" + latest).headers(h -> h.setBearerAuth(token))
                .exchange().expectStatus().isOk().expectBody()
                .jsonPath("$.data.items[0].notificationId").isEqualTo(page(1).items().getLast().notificationId())
                .jsonPath("$.data.nextCursor").isEmpty();
        client.patch().uri("/notifications/" + latest + "/read").headers(h -> h.setBearerAuth(token))
                .exchange().expectStatus().isForbidden();
        var writes = client.mutateWith(csrf());
        writes.patch().uri("/notifications/" + foreignId + "/read").headers(h -> h.setBearerAuth(token))
                .exchange().expectStatus().isNotFound();
        for (int i = 0; i < 2; i++) {
            writes.patch().uri("/notifications/" + latest + "/read").headers(h -> h.setBearerAuth(token))
                    .exchange().expectStatus().isOk();
        }
        assertThat(page(1).unreadCount()).isOne();
        writes.post().uri("/notifications/read-all").headers(h -> h.setBearerAuth(token))
                .exchange().expectStatus().isOk();
        assertThat(page(1).items()).isEmpty();
        assertThat(page(2).unreadCount()).isOne();
    }
}
