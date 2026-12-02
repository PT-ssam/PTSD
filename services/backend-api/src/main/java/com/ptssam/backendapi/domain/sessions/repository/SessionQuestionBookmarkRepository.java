package com.ptssam.backendapi.domain.sessions.repository;

import com.ptssam.backendapi.domain.sessions.dto.SessionQuestionBookmarkResponse;
import lombok.RequiredArgsConstructor;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.stereotype.Repository;
import reactor.core.publisher.Mono;

import java.time.OffsetDateTime;
import java.util.List;
import java.util.Optional;

@Repository
@RequiredArgsConstructor
public class SessionQuestionBookmarkRepository {
    private static final String OWNED_PROJECT = """
            SELECT p.id
            FROM projects p
            JOIN users u ON u.id = p.user_id AND u.deleted_at IS NULL AND u.auth_version = :authVersion
            WHERE p.user_id = :userId AND p.deleted_at IS NULL
            """;

    private static final String OWNED_REPORT = """
            WITH owned AS (
                SELECT s.id, r.report
                FROM sessions s
                JOIN session_reports r ON r.session_id = s.id
                WHERE s.id = :sessionId AND s.user_id = :userId AND s.status = 'EVALUATED'
                  AND s.project_id IN (
            """ + OWNED_PROJECT + """
                  )
            )
            """;

    private final DatabaseClient database;

    // 소유한 회차의 질문 참조가 유일하고 본 답변이 있을 때만 저장한다.
    public Mono<SaveResult> save(long sessionId, String questionRef, long userId, int authVersion) {
        return database.sql(OWNED_REPORT + """
                , matched AS (
                    SELECT id, jsonb_path_query_array(report, '$.questions[*] ? (@.questionRef == $ref)',
                        jsonb_build_object('ref', CAST(:questionRef AS text))) AS questions
                    FROM owned
                ), answered AS (
                    SELECT id FROM matched
                    WHERE jsonb_array_length(questions) = 1 AND EXISTS (
                        SELECT 1
                        FROM jsonb_path_query(questions->0,
                            '$ ? (@.turns.type() == "array").turns[*] ? (@.kind == "MAIN").transcript'
                        ) AS answer(transcript)
                        WHERE jsonb_typeof(answer.transcript) = 'string'
                          AND (answer.transcript #>> '{}') ~ '[^[:space:]]'
                    )
                ), inserted AS (
                    INSERT INTO session_question_bookmarks (session_id, question_ref)
                    SELECT id, :questionRef FROM answered
                    ON CONFLICT (session_id, question_ref) DO NOTHING
                )
                SELECT EXISTS (SELECT 1 FROM owned) AS owned,
                       EXISTS (SELECT 1 FROM matched WHERE jsonb_array_length(questions) > 1) AS duplicate,
                       EXISTS (SELECT 1 FROM answered) AS answered
                """).bind("sessionId", sessionId)
                .bind("questionRef", questionRef)
                .bind("userId", userId)
                .bind("authVersion", authVersion)
                .map((row, metadata) -> new SaveResult(Boolean.TRUE.equals(row.get("owned", Boolean.class)),
                        Boolean.TRUE.equals(row.get("duplicate", Boolean.class)),
                        Boolean.TRUE.equals(row.get("answered", Boolean.class))))
                .one();
    }

    // 타인 회차는 숨기고 소유 회차에서는 이미 해제한 북마크의 재요청도 성공으로 처리한다.
    public Mono<Boolean> delete(long sessionId, String questionRef, long userId, int authVersion) {
        return database.sql(OWNED_REPORT + """
                , deleted AS (
                    DELETE FROM session_question_bookmarks b
                    USING owned
                    WHERE b.session_id = owned.id AND b.question_ref = :questionRef
                )
                SELECT EXISTS (SELECT 1 FROM owned)
                """).bind("sessionId", sessionId)
                .bind("questionRef", questionRef)
                .bind("userId", userId)
                .bind("authVersion", authVersion)
                .mapValue(Boolean.class)
                .one();
    }

    // 질문 문장은 원래 회차 보고서에서 읽고, 빈 목록과 타인 프로젝트를 구분한다.
    public Mono<List<SessionQuestionBookmarkResponse>> findOwned(long projectId, Long sessionId,
                                                               long userId, int authVersion) {
        var query = database.sql("""
                WITH owned_project AS (
                """ + OWNED_PROJECT + """
                  AND p.id = :projectId
                )
                SELECT b.session_id, b.question_ref, b.question, b.created_at
                FROM owned_project p
                LEFT JOIN LATERAL (
                    SELECT b.session_id, b.question_ref, b.created_at,
                           jsonb_path_query_first(r.report,
                               '$.questions[*] ? (@.questionRef == $ref && @.turns.type() == "array").turns[*] ? (@.kind == "MAIN").question',
                               jsonb_build_object('ref', b.question_ref)) #>> '{}' AS question
                    FROM sessions s
                    JOIN session_question_bookmarks b ON b.session_id = s.id
                    JOIN session_reports r ON r.session_id = s.id
                    WHERE s.project_id = p.id AND s.user_id = :userId AND s.status = 'EVALUATED'
                      AND (:sessionId IS NULL OR s.id = :sessionId)
                ) b ON TRUE
                ORDER BY b.created_at DESC, b.session_id DESC, b.question_ref
                """).bind("projectId", projectId)
                .bind("userId", userId)
                .bind("authVersion", authVersion);
        query = sessionId == null ? query.bindNull("sessionId", Long.class) : query.bind("sessionId", sessionId);
        return query.map((row, metadata) -> {
                    Long id = row.get("session_id", Long.class);
                    if (id == null) {
                        return Optional.<SessionQuestionBookmarkResponse>empty();
                    }
                    return Optional.of(new SessionQuestionBookmarkResponse(id.toString(),
                            row.get("question_ref", String.class), row.get("question", String.class),
                            row.get("created_at", OffsetDateTime.class)));
                })
                .all()
                .collectList()
                .filter(rows -> !rows.isEmpty())
                .map(rows -> rows.stream().flatMap(Optional::stream).toList());
    }

    public record SaveResult(boolean owned, boolean duplicate, boolean answered) {}
}
