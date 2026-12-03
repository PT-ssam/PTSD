package com.ptssam.backendapi.domain.notifications;

import io.r2dbc.spi.Row;
import java.time.OffsetDateTime;
import lombok.RequiredArgsConstructor;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.stereotype.Repository;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

@Repository
@RequiredArgsConstructor
class NotificationRepository {
    private final DatabaseClient db;

    private static final String VISIBLE_PROJECT = """
             AND (user_notifications.project_id IS NULL OR EXISTS (SELECT 1 FROM projects p WHERE p.id = user_notifications.project_id
                         AND p.user_id = user_notifications.user_id AND p.deleted_at IS NULL))
            """;

    // 기존 FE·SSE 응답은 동일하게 유지하고, 종류별 표시 값만 JSON에서 읽는다.
    private static final String ITEM_COLUMNS = """
            notification_id, type, project_id, created_at, read_at,
            payload->>'projectTitle' AS project_title, payload->>'sessionId' AS session_id,
            payload->>'sessionMode' AS session_mode, CAST(payload->>'sessionSeq' AS bigint) AS session_seq,
            payload->>'personaSetId' AS persona_set_id
            """;

    Mono<NotificationItem> insert(long userId, String type, long projectId, Long sessionId,
                                  Long personaSetId, String eventKey) {
        var query = db.sql("""
                INSERT INTO user_notifications
                    (user_id, type, project_id, payload, event_key)
                SELECT p.user_id, CAST(:type AS text), p.id, jsonb_strip_nulls(jsonb_build_object(
                       'projectTitle', p.title, 'sessionId', s.id::text, 'sessionMode', s.mode::text, 'sessionSeq',
                       CASE WHEN s.started_at IS NOT NULL THEN (
                           SELECT count(*) FROM sessions prev
                           WHERE prev.project_id = p.id AND prev.mode = s.mode AND prev.user_id = p.user_id
                             AND prev.status <> 'CANCELLED' AND (prev.started_at, prev.id) <= (s.started_at, s.id)
                       ) END, 'personaSetId', CAST(:personaSetId AS text))), :eventKey
                FROM projects p
                LEFT JOIN sessions s ON s.id = :sessionId AND s.project_id = p.id AND s.user_id = p.user_id
                WHERE p.id = :projectId AND p.user_id = :userId AND p.deleted_at IS NULL
                    AND (CAST(:sessionId AS bigint) IS NULL OR s.id IS NOT NULL)
                ON CONFLICT (user_id, event_key) DO NOTHING
                RETURNING
                """ + ITEM_COLUMNS).bind("userId", userId).bind("type", type).bind("projectId", projectId).bind("eventKey", eventKey);
        query = sessionId == null ? query.bindNull("sessionId", Long.class) : query.bind("sessionId", sessionId);
        query = personaSetId == null ? query.bindNull("personaSetId", String.class) : query.bind("personaSetId", personaSetId.toString());
        var inserted = query.map((row, metadata) -> item(row)).one();
        if (sessionId == null) return inserted;

        // 빈 결과가 정상 재전송인지 잘못된 회차 참조인지 구분한다. 정상 삽입은 추가 조회하지 않는다.
        return inserted.switchIfEmpty(Mono.defer(() -> db.sql("""
                        SELECT EXISTS (SELECT 1 FROM sessions
                                       WHERE id = :sessionId AND project_id = :projectId AND user_id = :userId)
                        """).bind("sessionId", sessionId).bind("projectId", projectId).bind("userId", userId)
                .mapValue(Boolean.class).one()
                .flatMap(matches -> matches ? Mono.empty()
                        : Mono.error(new IllegalArgumentException("알림의 회차가 수신자와 프로젝트에 속하지 않습니다.")))));
    }

    Flux<NotificationItem> page(long userId, boolean unread, Long cursor, int limit) {
        var query = db.sql("SELECT " + ITEM_COLUMNS + " FROM user_notifications WHERE user_id = :userId"
                + VISIBLE_PROJECT
                + (unread ? " AND read_at IS NULL" : "")
                + (cursor != null ? " AND notification_id < :cursor" : "")
                + " ORDER BY notification_id DESC LIMIT :limit").bind("userId", userId).bind("limit", limit);
        if (cursor != null) query = query.bind("cursor", cursor);
        return query.map((row, metadata) -> item(row)).all();
    }

    Mono<Long> unreadCount(long userId) {
        return db.sql("SELECT count(*) FROM user_notifications WHERE user_id = :userId AND read_at IS NULL" + VISIBLE_PROJECT)
                .bind("userId", userId).map((row, metadata) -> row.get(0, Long.class)).one();
    }

    Mono<Long> read(long userId, long id) {
        return db.sql("""
                UPDATE user_notifications SET read_at = COALESCE(read_at, CURRENT_TIMESTAMP)
                WHERE user_id = :userId AND notification_id = :id
                """ + VISIBLE_PROJECT).bind("userId", userId).bind("id", id).fetch().rowsUpdated();
    }

    Mono<Void> readAll(long userId) {
        return db.sql("UPDATE user_notifications SET read_at = CURRENT_TIMESTAMP WHERE user_id = :userId AND read_at IS NULL" + VISIBLE_PROJECT)
                .bind("userId", userId).fetch().rowsUpdated().then();
    }

    private static NotificationItem item(Row row) {
        return new NotificationItem(id(row, "notification_id"), row.get("type", String.class),
                id(row, "project_id"), row.get("project_title", String.class), row.get("session_id", String.class),
                row.get("session_mode", String.class), row.get("session_seq", Long.class), row.get("persona_set_id", String.class),
                row.get("created_at", OffsetDateTime.class), row.get("read_at", OffsetDateTime.class));
    }

    private static String id(Row row, String column) {
        Long value = row.get(column, Long.class);
        return value == null ? null : value.toString();
    }
}
