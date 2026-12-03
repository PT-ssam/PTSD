package com.ptssam.backendapi.domain.fielddata.repository;

import com.ptssam.backendapi.domain.fielddata.dto.FieldDataModels.SearchMatch;
import com.ptssam.backendapi.domain.fielddata.entity.FieldQuestionSource;
import io.r2dbc.spi.Row;
import lombok.RequiredArgsConstructor;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.stereotype.Repository;
import reactor.core.publisher.Mono;

import java.time.LocalDate;
import java.util.List;
import java.util.Optional;
import java.util.UUID;

@Repository
@RequiredArgsConstructor
public class FieldDataSearchRepository {
    private final DatabaseClient database;

    private static final String JOB_SCOPE = """
                WITH scope AS (
                    SELECT p.id AS project_id, p.user_id, person.persona_field_id, person.field_data_id
                    FROM persona_generation_jobs j
                    JOIN persona_sets s USING (persona_set_id)
                    JOIN projects p ON p.id = s.project_id AND p.deleted_at IS NULL
                    JOIN users u ON u.id = p.user_id AND u.deleted_at IS NULL
                    JOIN persona_set_members m USING (persona_set_id)
                    JOIN personas person ON person.persona_id = m.persona_id AND person.project_id = p.id
                    WHERE j.persona_generation_job_id = :jobId AND j.attempt_no = :attemptNo
                      AND j.dispatch_attempts > 0 AND j.status IN ('PENDING', 'DISPATCHED')
                      AND j.dispatch_rejection_retry_at IS NULL
                      AND person.persona_id = :personaId AND person.prompt IS NULL
                      AND (person.field_data_id IS NULL OR EXISTS (
                          SELECT 1 FROM field_data linked WHERE linked.id = person.field_data_id
                            AND linked.deleted_at IS NULL
                            AND linked.question_version = person.field_data_question_version))
                )
                """;

    // 선택한 자료의 같은 분야 Q&A만 현재 생성 작업에 반환한다.
    public Mono<String> findSelected(UUID jobId, int attemptNo, long personaId) {
        return database.sql(JOB_SCOPE + """
                SELECT jsonb_build_object('fieldDataId', d.id::text, 'items',
                    jsonb_agg(jsonb_build_object('fieldQuestionId', q.id::text,
                        'fieldCode', f.code, 'question', q.question_text, 'answer', q.answer_text,
                        'sourceType', q.source_type, 'askedAt', q.asked_at) ORDER BY q.id))::text
                FROM scope s
                JOIN field_data d ON d.id = s.field_data_id AND d.user_id = s.user_id AND d.deleted_at IS NULL
                JOIN field_data_qa_items q ON q.field_data_id = d.id AND q.persona_field_id = s.persona_field_id
                JOIN persona_fields f ON f.persona_field_id = q.persona_field_id
                GROUP BY d.id
                """).bind("jobId", jobId).bind("attemptNo", attemptNo).bind("personaId", personaId)
                .mapValue(String.class).one();
    }

    // 작업 권한과 순위를 한 SQL에서 확인하고, 상위 후보의 Q&A 본문만 조인한다.
    public Mono<List<SearchMatch>> search(UUID jobId, int attemptNo, long personaId, String model, String embedding) {
        return database.sql(JOB_SCOPE + """
                , candidates AS MATERIALIZED (
                    SELECT q.id, COALESCE(d.source_project_id = s.project_id, false) AS same_project,
                           q.embedding OPERATOR(public.<=>) CAST(:embedding AS public.vector) AS distance
                    FROM scope s
                    JOIN field_data d ON d.user_id = s.user_id AND d.deleted_at IS NULL
                    JOIN field_data_qa_items q ON q.field_data_id = d.id AND q.persona_field_id = s.persona_field_id
                    WHERE q.embedding_model = :model AND public.vector_norm(q.embedding) > 0
                ), best AS (
                    (SELECT id, same_project, distance FROM candidates WHERE same_project ORDER BY distance, id LIMIT 3)
                    UNION ALL
                    (SELECT id, same_project, distance FROM candidates WHERE NOT same_project ORDER BY distance, id LIMIT 2)
                )
                SELECT q.id::text AS id, q.field_data_id::text AS field_data_id, d.source_project_id::text AS project_id,
                       f.code AS field_code, q.question_text, q.answer_text, q.source_type, q.asked_at,
                       b.same_project, 1 - b.distance AS score
                FROM scope
                LEFT JOIN best b ON TRUE
                LEFT JOIN field_data_qa_items q ON q.id = b.id
                LEFT JOIN field_data d ON d.id = q.field_data_id
                LEFT JOIN persona_fields f ON f.persona_field_id = q.persona_field_id
                ORDER BY b.same_project DESC, b.distance, b.id
                """).bind("jobId", jobId)
                .bind("attemptNo", attemptNo)
                .bind("personaId", personaId)
                .bind("model", model)
                .bind("embedding", embedding)
                .map((row, metadata) -> match(row))
                .all()
                // 유효한 작업에 결과가 없으면 LEFT JOIN의 빈 행을 받아 빈 목록을 반환한다.
                .collectList()
                .filter(rows -> !rows.isEmpty())
                .map(rows -> rows.stream().flatMap(Optional::stream).toList());
    }

    private static Optional<SearchMatch> match(Row row) {
        String id = row.get("id", String.class);
        if (id == null) return Optional.empty();
        return Optional.of(new SearchMatch(id, row.get("field_data_id", String.class),
                row.get("project_id", String.class), row.get("field_code", String.class),
                row.get("question_text", String.class), row.get("answer_text", String.class),
                FieldQuestionSource.valueOf(row.get("source_type", String.class)), row.get("asked_at", LocalDate.class),
                row.get("same_project", Boolean.class), row.get("score", Double.class)));
    }
}
