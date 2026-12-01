package com.ptssam.backendapi.domain.fielddata.repository;

import com.ptssam.backendapi.domain.fielddata.dto.FieldDataModels.QaInput;
import com.ptssam.backendapi.domain.fielddata.dto.FieldDataModels.QaItem;
import com.ptssam.backendapi.domain.fielddata.dto.FieldDataModels.Summary;
import com.ptssam.backendapi.domain.fielddata.entity.FieldQuestionSource;
import io.r2dbc.spi.Row;
import lombok.RequiredArgsConstructor;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.stereotype.Repository;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

import java.time.LocalDate;
import java.time.OffsetDateTime;
import java.util.Arrays;

@Repository
@RequiredArgsConstructor
public class FieldDataRepository {
    private static final String OWNED_SUMMARIES = """
            SELECT d.id::text AS id, d.title, d.source_project_id::text AS source_project_id, d.created_at,
                   (SELECT count(*) FROM field_data_qa_items q WHERE q.field_data_id = d.id) AS question_count,
                   ARRAY(SELECT DISTINCT q.persona_field_id FROM field_data_qa_items q
                         WHERE q.field_data_id = d.id ORDER BY q.persona_field_id) AS field_ids
            FROM field_data d
            WHERE d.user_id = :userId AND d.deleted_at IS NULL
            """;
    private final DatabaseClient db;

    public Flux<Summary> list(long userId) {
        return db.sql(OWNED_SUMMARIES + " ORDER BY d.id DESC").bind("userId", userId)
                .map((row, metadata) -> summary(row)).all();
    }

    public Mono<Summary> find(long userId, long id) {
        return db.sql(OWNED_SUMMARIES + " AND d.id = :id").bind("userId", userId).bind("id", id)
                .map((row, metadata) -> summary(row)).one();
    }

    private static Summary summary(Row row) {
        return new Summary(row.get("id", String.class), row.get("title", String.class),
                row.get("source_project_id", String.class), row.get("created_at", OffsetDateTime.class),
                row.get("question_count", Long.class),
                Arrays.stream(row.get("field_ids", Long[].class)).map(String::valueOf).toList());
    }

    public Flux<QaItem> items(long id) {
        return db.sql("""
                SELECT q.id::text AS id, f.persona_field_id::text AS field_id, f.code, q.question_text,
                       q.answer_text, q.source_type, q.asked_at
                FROM field_data_qa_items q JOIN persona_fields f USING (persona_field_id)
                WHERE q.field_data_id = :id ORDER BY q.id
                """).bind("id", id).map((row, metadata) -> new QaItem(row.get("id", String.class),
                        row.get("field_id", String.class), row.get("code", String.class),
                        row.get("question_text", String.class), row.get("answer_text", String.class),
                        FieldQuestionSource.valueOf(row.get("source_type", String.class)), row.get("asked_at", LocalDate.class)))
                .all();
    }

    // 임베딩 요청 전에 출처 프로젝트의 소유권을 확인한다.
    public Mono<Boolean> ownsSourceProject(long userId, long sourceProjectId) {
        return db.sql("""
                SELECT EXISTS (
                    SELECT 1 FROM projects p
                    JOIN users u ON u.id = p.user_id AND u.deleted_at IS NULL
                    WHERE p.id = :projectId AND p.user_id = :userId AND p.deleted_at IS NULL
                )
                """).bind("projectId", sourceProjectId).bind("userId", userId).mapValue(Boolean.class).one();
    }

    public Mono<Long> insert(long userId, String title, Long sourceProjectId) {
        var statement = db.sql("""
                INSERT INTO field_data (user_id, title, source_project_id)
                SELECT u.id, :title, CAST(:projectId AS bigint) FROM users u
                WHERE u.id = :userId AND u.deleted_at IS NULL AND (
                    CAST(:projectId AS bigint) IS NULL OR EXISTS (
                        SELECT 1 FROM projects p
                        WHERE p.id = :projectId AND p.user_id = u.id AND p.deleted_at IS NULL FOR SHARE
                    )
                )
                FOR SHARE OF u
                RETURNING id
                """).bind("userId", userId).bind("title", title);
        return (sourceProjectId == null ? statement.bindNull("projectId", Long.class)
                : statement.bind("projectId", sourceProjectId)).mapValue(Long.class).one();
    }

    public Mono<Long> insertItem(long fieldDataId, QaInput input, String model, String embedding) {
        var statement = db.sql("""
                INSERT INTO field_data_qa_items (field_data_id, persona_field_id, question_text, answer_text,
                                                 source_type, asked_at, embedding_model, embedding)
                SELECT :id, f.persona_field_id, :question, :answer, :source, :askedAt, :model,
                       CAST(:embedding AS public.vector)
                FROM persona_fields f WHERE f.persona_field_id = :fieldId AND f.is_active
                FOR SHARE OF f
                """).bind("id", fieldDataId).bind("fieldId", input.personaFieldId())
                .bind("question", input.question().strip()).bind("source", input.sourceType().name())
                .bind("model", model).bind("embedding", embedding);
        statement = input.answer() == null ? statement.bindNull("answer", String.class)
                : statement.bind("answer", input.answer().strip());
        return (input.askedAt() == null ? statement.bindNull("askedAt", LocalDate.class)
                : statement.bind("askedAt", input.askedAt())).fetch().rowsUpdated();
    }

    public Mono<Boolean> delete(long userId, long id) {
        return db.sql("""
                UPDATE field_data SET deleted_at = CURRENT_TIMESTAMP
                WHERE id = :id AND user_id = :userId AND deleted_at IS NULL
                """).bind("id", id).bind("userId", userId).fetch().rowsUpdated().map(updated -> updated == 1);
    }
}
