package com.ptssam.backendapi.domain.aistate.repository;

import com.ptssam.backendapi.domain.aistate.dto.AiStateWriteResult;
import com.ptssam.backendapi.domain.aistate.entity.AiState;
import io.r2dbc.spi.Row;
import java.time.OffsetDateTime;
import lombok.RequiredArgsConstructor;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.stereotype.Repository;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;
import tools.jackson.databind.ObjectMapper;

@Repository
@RequiredArgsConstructor
public class AiStateRepository {
    private static final String COLUMNS = "namespace, state_key, tag, CAST(body AS text) AS body, version, updated_at";

    private final DatabaseClient db;
    private final ObjectMapper mapper;

    public Mono<AiState> find(String namespace, String key) {
        return db.sql("SELECT " + COLUMNS + " FROM ai_states WHERE namespace = :namespace AND state_key = :key")
                .bind("namespace", namespace).bind("key", key)
                .map((row, metadata) -> state(row)).one();
    }

    public Flux<AiState> page(String namespace, String prefix, String tag, String after, int limit) {
        var sql = new StringBuilder("SELECT " + COLUMNS + " FROM ai_states WHERE namespace = :namespace");
        if (prefix != null) sql.append(" AND starts_with(state_key, :prefix)");
        if (tag != null) sql.append(" AND tag = :tag");
        if (after != null) sql.append(" AND state_key COLLATE \"C\" > :after");
        sql.append(" ORDER BY state_key COLLATE \"C\" LIMIT :limit");
        var query = db.sql(sql.toString()).bind("namespace", namespace).bind("limit", limit);
        if (prefix != null) query = query.bind("prefix", prefix);
        if (tag != null) query = query.bind("tag", tag);
        if (after != null) query = query.bind("after", after);
        return query.map((row, metadata) -> state(row)).all();
    }

    // 조건 없는 쓰기: 있으면 덮어쓰고 버전을 올린다.
    public Mono<AiStateWriteResult> upsert(String namespace, String key, String tag, String body) {
        return bindWrite(db.sql("""
                INSERT INTO ai_states (namespace, state_key, tag, body)
                VALUES (:namespace, :key, :tag, CAST(:body AS jsonb))
                ON CONFLICT (namespace, state_key) DO UPDATE
                    SET tag = EXCLUDED.tag, body = EXCLUDED.body, version = ai_states.version + 1,
                        updated_at = CURRENT_TIMESTAMP
                RETURNING version, (xmax = 0) AS created
                """), namespace, key, tag, body).map((row, metadata) -> result(row)).one();
    }

    // 없을 때만 만든다. 이미 있으면 빈 결과.
    public Mono<AiStateWriteResult> insertIfAbsent(String namespace, String key, String tag, String body) {
        return bindWrite(db.sql("""
                INSERT INTO ai_states (namespace, state_key, tag, body)
                VALUES (:namespace, :key, :tag, CAST(:body AS jsonb))
                ON CONFLICT (namespace, state_key) DO NOTHING
                RETURNING version, TRUE AS created
                """), namespace, key, tag, body).map((row, metadata) -> result(row)).one();
    }

    // 현재 버전이 expected 일 때만 바꾼다. 맞지 않으면 빈 결과.
    public Mono<AiStateWriteResult> updateIfVersion(String namespace, String key, String tag, String body, long expected) {
        return bindWrite(db.sql("""
                UPDATE ai_states SET tag = :tag, body = CAST(:body AS jsonb), version = version + 1,
                       updated_at = CURRENT_TIMESTAMP
                WHERE namespace = :namespace AND state_key = :key AND version = :expected
                RETURNING version, FALSE AS created
                """), namespace, key, tag, body).bind("expected", expected).map((row, metadata) -> result(row)).one();
    }

    public Mono<Long> delete(String namespace, String key) {
        return db.sql("DELETE FROM ai_states WHERE namespace = :namespace AND state_key = :key")
                .bind("namespace", namespace).bind("key", key).fetch().rowsUpdated();
    }

    private DatabaseClient.GenericExecuteSpec bindWrite(DatabaseClient.GenericExecuteSpec spec, String namespace,
                                                        String key, String tag, String body) {
        spec = spec.bind("namespace", namespace).bind("key", key).bind("body", body);
        return tag == null ? spec.bindNull("tag", String.class) : spec.bind("tag", tag);
    }

    private AiStateWriteResult result(Row row) {
        return new AiStateWriteResult(row.get("version", Long.class), Boolean.TRUE.equals(row.get("created", Boolean.class)));
    }

    private AiState state(Row row) {
        return new AiState(row.get("namespace", String.class), row.get("state_key", String.class),
                row.get("tag", String.class), mapper.readTree(row.get("body", String.class)),
                row.get("version", Long.class), row.get("updated_at", OffsetDateTime.class));
    }
}
