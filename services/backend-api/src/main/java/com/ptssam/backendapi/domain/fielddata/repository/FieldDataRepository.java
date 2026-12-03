package com.ptssam.backendapi.domain.fielddata.repository;

import com.ptssam.backendapi.domain.fielddata.dto.FieldDataModels.QaInput;
import com.ptssam.backendapi.domain.fielddata.dto.FieldDataModels.QaItem;
import com.ptssam.backendapi.domain.fielddata.dto.FieldDataModels.QaUpdateRequest;
import com.ptssam.backendapi.domain.fielddata.dto.FieldDataModels.TrashItem;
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
            SELECT d.id::text AS id, d.title, d.source_project_id::text AS source_project_id, d.created_at, d.result,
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
                Arrays.stream(row.get("field_ids", Long[].class)).map(String::valueOf).toList(), row.get("result", String.class));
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

    public Mono<Long> insert(long userId, String title, Long sourceProjectId, String result) {
        var statement = db.sql("""
                INSERT INTO field_data (user_id, title, source_project_id, result)
                SELECT u.id, :title, CAST(:projectId AS bigint), :result FROM users u
                WHERE u.id = :userId AND u.deleted_at IS NULL AND (
                    CAST(:projectId AS bigint) IS NULL OR EXISTS (
                        SELECT 1 FROM projects p
                        WHERE p.id = :projectId AND p.user_id = u.id AND p.deleted_at IS NULL FOR SHARE
                    )
                )
                FOR SHARE OF u
                RETURNING id
                """).bind("userId", userId).bind("title", title).bind("result", result);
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

    public Flux<TrashItem> trash(long userId, long offset, int size, OffsetDateTime beforeDeletedAt, Long beforeId) {
        var query = db.sql("""
                SELECT d.id::text AS id, d.title, d.deleted_at,
                       (SELECT count(*) FROM field_data_qa_items q WHERE q.field_data_id = d.id) AS qa_count
                FROM field_data d WHERE d.user_id = :userId AND d.deleted_at IS NOT NULL
                  AND (CAST(:beforeDeletedAt AS timestamptz) IS NULL
                       OR (d.deleted_at, d.id) < (:beforeDeletedAt, :beforeId))
                ORDER BY d.deleted_at DESC, d.id DESC LIMIT :size OFFSET :offset
                """).bind("userId", userId).bind("size", size).bind("offset", offset);
        query = beforeDeletedAt == null
                ? query.bindNull("beforeDeletedAt", OffsetDateTime.class).bindNull("beforeId", Long.class)
                : query.bind("beforeDeletedAt", beforeDeletedAt).bind("beforeId", beforeId);
        return query.map((row, metadata) -> new TrashItem(row.get("id", String.class), row.get("title", String.class),
                        row.get("deleted_at", OffsetDateTime.class), row.get("qa_count", Long.class))).all();
    }

    public Mono<Boolean> restore(long userId, long id) {
        return db.sql("""
                UPDATE field_data SET deleted_at = NULL, question_version = question_version + 1
                WHERE id = :id AND user_id = :userId AND deleted_at IS NOT NULL
                """).bind("id", id).bind("userId", userId).fetch().rowsUpdated().map(updated -> updated == 1);
    }

    public Mono<Long> linkedPersonaCount(long userId, long id) {
        return db.sql("""
                SELECT count(DISTINCT links.persona_id)
                FROM (
                    SELECT persona_id FROM personas WHERE field_data_id = :id
                    UNION
                    SELECT l.persona_id FROM session_persona_field_data_links l
                    JOIN sessions s ON s.id = l.session_id AND s.user_id = :userId
                    WHERE l.field_data_id = :id
                ) links
                JOIN personas persona USING (persona_id)
                JOIN projects p ON p.id = persona.project_id
                WHERE p.user_id = :userId AND p.deleted_at IS NULL
                  AND EXISTS (SELECT 1 FROM field_data_qa_items q
                              WHERE q.field_data_id = :id AND q.persona_field_id = persona.persona_field_id)
                """).bind("id", id).bind("userId", userId).mapValue(Long.class).one();
    }

    public Mono<Boolean> update(long userId, long id, String title, String result) {
        var statement = db.sql("""
                UPDATE field_data SET title = COALESCE(:title, title), result = COALESCE(:result, result)
                WHERE id = :id AND user_id = :userId AND deleted_at IS NULL
                """).bind("id", id).bind("userId", userId);
        statement = title == null ? statement.bindNull("title", String.class) : statement.bind("title", title);
        statement = result == null ? statement.bindNull("result", String.class) : statement.bind("result", result);
        return statement.fetch().rowsUpdated().map(updated -> updated == 1);
    }

    // 질문 편집, 휴지통 이동과 복구를 같은 자료 행의 잠금으로 직렬화한다.
    public Mono<Long> lockActive(long userId, long id) {
        return db.sql("""
                SELECT id FROM field_data
                WHERE id = :id AND user_id = :userId AND deleted_at IS NULL FOR UPDATE
                """).bind("id", id).bind("userId", userId).mapValue(Long.class).one();
    }

    public Mono<Boolean> ownsActive(long userId, long id, Long questionId) {
        var statement = db.sql("""
                SELECT EXISTS (SELECT 1 FROM field_data d
                    WHERE d.id = :id AND d.user_id = :userId AND d.deleted_at IS NULL
                      AND (CAST(:questionId AS bigint) IS NULL OR EXISTS (
                          SELECT 1 FROM field_data_qa_items q WHERE q.field_data_id = d.id AND q.id = :questionId)))
                """).bind("id", id).bind("userId", userId);
        return (questionId == null ? statement.bindNull("questionId", Long.class)
                : statement.bind("questionId", questionId)).mapValue(Boolean.class).one();
    }

    public Mono<Long> questionCount(long id) {
        return db.sql("SELECT count(*) FROM field_data_qa_items WHERE field_data_id = :id")
                .bind("id", id).mapValue(Long.class).one();
    }

    public Mono<String> findQuestionText(long id, long questionId) {
        return db.sql("SELECT question_text FROM field_data_qa_items WHERE field_data_id = :id AND id = :questionId")
                .bind("id", id).bind("questionId", questionId).mapValue(String.class).one();
    }

    // 자료 행을 잠근 트랜잭션에서 입력을 비교하고, 실제로 바뀐 질문만 갱신한다.
    public Mono<Boolean> updateItem(long id, long questionId, QaUpdateRequest input, boolean hasAnswer,
                                 String model, String embedding) {
        var statement = db.sql("""
                WITH allowed_field AS (
                    SELECT f.persona_field_id
                    FROM field_data_qa_items q JOIN persona_fields f
                      ON f.persona_field_id = COALESCE(:fieldId, q.persona_field_id)
                    WHERE q.field_data_id = :id AND q.id = :questionId
                      AND (f.is_active OR f.persona_field_id = q.persona_field_id)
                    FOR SHARE OF f
                ), updated AS (
                    UPDATE field_data_qa_items q
                    SET persona_field_id = f.persona_field_id, question_text = COALESCE(:question, q.question_text),
                        answer_text = CASE WHEN :hasAnswer THEN :answer ELSE q.answer_text END,
                        embedding_model = CASE WHEN q.question_text IS DISTINCT FROM COALESCE(:question, q.question_text)
                                               THEN :model ELSE q.embedding_model END,
                        embedding = CASE WHEN q.question_text IS DISTINCT FROM COALESCE(:question, q.question_text)
                                         THEN CAST(:embedding AS public.vector) ELSE q.embedding END
                    FROM allowed_field f
                    WHERE q.field_data_id = :id AND q.id = :questionId
                      AND (q.persona_field_id, q.question_text, q.answer_text) IS DISTINCT FROM
                          (f.persona_field_id, COALESCE(:question, q.question_text),
                           CASE WHEN :hasAnswer THEN :answer ELSE q.answer_text END)
                    RETURNING q.id
                )
                SELECT EXISTS (SELECT 1 FROM updated) WHERE EXISTS (SELECT 1 FROM allowed_field)
                """).bind("id", id).bind("questionId", questionId).bind("hasAnswer", hasAnswer).bind("model", model);
        statement = input.personaFieldId() == null ? statement.bindNull("fieldId", Long.class)
                : statement.bind("fieldId", input.personaFieldId());
        statement = input.question() == null ? statement.bindNull("question", String.class)
                : statement.bind("question", input.question().strip());
        statement = embedding == null ? statement.bindNull("embedding", String.class)
                : statement.bind("embedding", embedding);
        return (!hasAnswer || input.answer().isNull() ? statement.bindNull("answer", String.class)
                : statement.bind("answer", input.answer().asString().strip())).mapValue(Boolean.class).one();
    }

    public Mono<Void> bumpQuestionVersion(long id) {
        return db.sql("UPDATE field_data SET question_version = question_version + 1 WHERE id = :id")
                .bind("id", id).then();
    }

    public Mono<Boolean> deleteItem(long id, long questionId) {
        return db.sql("DELETE FROM field_data_qa_items WHERE field_data_id = :id AND id = :questionId")
                .bind("id", id).bind("questionId", questionId).fetch().rowsUpdated().map(count -> count == 1);
    }

    public Mono<Boolean> delete(long userId, long id) {
        return db.sql("""
                UPDATE field_data SET deleted_at = CURRENT_TIMESTAMP, question_version = question_version + 1
                WHERE id = :id AND user_id = :userId AND deleted_at IS NULL
                """).bind("id", id).bind("userId", userId).fetch().rowsUpdated().map(updated -> updated == 1);
    }
}
