package com.ptssam.backendapi.domain.sessions.repository;

import lombok.RequiredArgsConstructor;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.stereotype.Repository;
import reactor.core.publisher.Mono;

import java.util.List;
import java.util.Map;

@Repository
@RequiredArgsConstructor
public class SessionFieldDataRepository {
    private final DatabaseClient database;

    // 참여한 위원만 설정 창에서 확정한 연결을 새 회차에 복사한다.
    public Mono<Void> insertConfiguredLinks(long sessionId) {
        return database.sql("""
                INSERT INTO session_persona_field_data_links (session_id, persona_id, field_data_id)
                SELECT sp.session_id, sp.persona_id, p.field_data_id
                FROM session_personas sp JOIN personas p USING (persona_id)
                WHERE sp.session_id = :sessionId AND p.field_data_id IS NOT NULL
                ON CONFLICT (session_id, persona_id) DO NOTHING
                """).bind("sessionId", sessionId).then();
    }

    // 준비 질문이 현재 자료에 기반한 것인지 자료 행을 잠근 뒤 확인한다.
    public Mono<Boolean> configuredLinksCurrent(long sessionId, long userId) {
        String participants = """
                FROM sessions s JOIN session_personas sp ON sp.session_id = s.id
                JOIN personas p USING (persona_id)
                JOIN field_data d ON d.id = p.field_data_id
                WHERE s.id = :sessionId AND s.user_id = :userId AND s.status = 'READY'
                """;
        return database.sql("SELECT d.id " + participants + " ORDER BY d.id FOR SHARE OF d")
                .bind("sessionId", sessionId).bind("userId", userId).mapValue(Long.class).all()
                .then(database.sql("SELECT NOT EXISTS (SELECT 1 " + participants + """
                        AND (d.deleted_at IS NOT NULL OR d.question_version <> p.field_data_question_version
                             OR NOT EXISTS (SELECT 1 FROM field_data_qa_items q
                                      WHERE q.field_data_id = d.id AND q.persona_field_id = p.persona_field_id)))
                        """).bind("sessionId", sessionId).bind("userId", userId).mapValue(Boolean.class).one());
    }

    // 세션 생성 트랜잭션에서 호출한다. 자료 삭제와 겹치면 공유 잠금으로 유효성을 다시 확인한다.
    public Mono<Long> insertLinks(long sessionId, long userId, Map<Long, Long> links) {
        var entries = List.copyOf(links.entrySet());
        Long[] dataIds = entries.stream().map(Map.Entry::getValue).toArray(Long[]::new);
        return database.sql("""
                SELECT id FROM field_data WHERE id = ANY(CAST(:dataIds AS bigint[])) AND user_id = :userId
                ORDER BY id FOR SHARE
                """).bind("dataIds", dataIds).bind("userId", userId).mapValue(Long.class).all()
                .then(database.sql("""
                INSERT INTO session_persona_field_data_links (session_id, persona_id, field_data_id)
                SELECT sp.session_id, sp.persona_id, d.id
                FROM unnest(CAST(:personaIds AS bigint[]), CAST(:dataIds AS bigint[])) AS requested(persona_id, data_id)
                JOIN session_personas sp ON sp.session_id = :sessionId AND sp.persona_id = requested.persona_id
                JOIN personas p ON p.persona_id = sp.persona_id
                JOIN field_data d ON d.id = requested.data_id AND d.user_id = :userId AND d.deleted_at IS NULL
                WHERE (p.field_data_id IS NULL OR p.field_data_id = requested.data_id)
                  AND EXISTS (
                    SELECT 1 FROM field_data_qa_items q
                    WHERE q.field_data_id = d.id AND q.persona_field_id = p.persona_field_id
                )
                """)
                .bind("sessionId", sessionId)
                .bind("userId", userId)
                .bind("personaIds", entries.stream().map(Map.Entry::getKey).toArray(Long[]::new))
                .bind("dataIds", dataIds)
                .fetch().rowsUpdated());
    }

    // 링크만 저장하므로 삭제된 자료는 이후 조회에서 제외한다.
    public Mono<String> findForActiveSession(long sessionId) {
        return database.sql("""
                WITH active_session AS (
                    SELECT s.id, s.user_id, s.project_id
                    FROM sessions s
                    JOIN projects p ON p.id = s.project_id AND p.user_id = s.user_id AND p.deleted_at IS NULL
                    JOIN users u ON u.id = s.user_id AND u.deleted_at IS NULL
                    WHERE s.id = :sessionId AND s.status IN ('IN_PROGRESS', 'PAUSED')
                ), selected AS (
                    SELECT l.persona_id, l.field_data_id, jsonb_agg(jsonb_build_object(
                        'fieldQuestionId', q.id::text, 'fieldCode', f.code, 'question', q.question_text,
                        'answer', q.answer_text, 'sourceType', q.source_type, 'askedAt', q.asked_at
                    ) ORDER BY q.id) AS items
                    FROM active_session s
                    JOIN session_persona_field_data_links l ON l.session_id = s.id
                    JOIN personas person ON person.persona_id = l.persona_id AND person.project_id = s.project_id
                    JOIN field_data d ON d.id = l.field_data_id AND d.user_id = s.user_id AND d.deleted_at IS NULL
                    JOIN field_data_qa_items q ON q.field_data_id = d.id AND q.persona_field_id = person.persona_field_id
                    JOIN persona_fields f ON f.persona_field_id = q.persona_field_id
                    GROUP BY l.persona_id, l.field_data_id
                )
                SELECT COALESCE((SELECT jsonb_agg(jsonb_build_object(
                    'personaId', persona_id::text, 'fieldDataId', field_data_id::text, 'items', items
                ) ORDER BY persona_id) FROM selected), '[]'::jsonb)::text
                FROM active_session
                """).bind("sessionId", sessionId).mapValue(String.class).one();
    }
}
