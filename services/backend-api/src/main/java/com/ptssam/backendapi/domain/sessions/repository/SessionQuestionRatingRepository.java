package com.ptssam.backendapi.domain.sessions.repository;

import com.ptssam.backendapi.domain.sessions.dto.QuestionRatingRequest;
import com.ptssam.backendapi.domain.sessions.dto.QuestionRatingResponse;
import com.ptssam.backendapi.global.security.JwtService.AccessClaims;
import lombok.RequiredArgsConstructor;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.stereotype.Repository;
import reactor.core.publisher.Mono;

import java.util.List;
import java.util.Optional;

@Repository
@RequiredArgsConstructor
public class SessionQuestionRatingRepository {
    private final DatabaseClient database;

    private static final String TARGET = SessionReportQueries.MATCHED_QUESTION + """
            , target AS (SELECT id FROM matched WHERE jsonb_array_length(questions) = 1)
            """;
    private static final String MATCH_COUNT = """
            SELECT jsonb_array_length(questions) AS matches FROM matched
            """;

    // 대상 확인과 쓰기를 같은 SQL에서 처리한다. 같은 평가를 재전송하면 수정 시각도 유지한다.
    public Mono<Integer> save(long sessionId, String ref, AccessClaims claims, QuestionRatingRequest request) {
        var query = owned(TARGET + """
                , saved AS (
                    INSERT INTO session_question_ratings AS r (session_id, question_ref, rating, reason)
                    SELECT id, :questionRef, :rating, :reason FROM target
                    ON CONFLICT (session_id, question_ref) DO UPDATE
                    SET rating = EXCLUDED.rating, reason = EXCLUDED.reason, updated_at = clock_timestamp()
                    WHERE (r.rating, r.reason) IS DISTINCT FROM (EXCLUDED.rating, EXCLUDED.reason)
                )
                """ + MATCH_COUNT, sessionId, claims)
                .bind("questionRef", ref).bind("rating", request.rating());
        query = request.reason() == null ? query.bindNull("reason", String.class) : query.bind("reason", request.reason());
        return query.mapValue(Integer.class).one();
    }

    public Mono<Integer> delete(long sessionId, String ref, AccessClaims claims) {
        return owned(TARGET + """
                , removed AS (
                    DELETE FROM session_question_ratings r USING target t
                    WHERE r.session_id = t.id AND r.question_ref = :questionRef
                )
                """ + MATCH_COUNT, sessionId, claims).bind("questionRef", ref).mapValue(Integer.class).one();
    }

    // 회차가 없으면 빈 Mono, 회차에 등록된 평가가 없으면 빈 목록을 반환한다.
    public Mono<List<QuestionRatingResponse>> list(long sessionId, AccessClaims claims) {
        return owned(SessionReportQueries.OWNED_REPORT + """
                SELECT r.question_ref, r.rating, r.reason FROM owned o
                LEFT JOIN session_question_ratings r ON r.session_id = o.id
                ORDER BY r.question_ref
                """, sessionId, claims)
                .map((row, meta) -> Optional.ofNullable(row.get("question_ref", String.class))
                        .map(ref -> new QuestionRatingResponse(ref, row.get("rating", String.class),
                                row.get("reason", String.class))))
                .all().collectList().filter(rows -> !rows.isEmpty())
                .map(rows -> rows.stream().flatMap(Optional::stream).toList());
    }

    private DatabaseClient.GenericExecuteSpec owned(String sql, long sessionId, AccessClaims claims) {
        return database.sql(sql).bind("sessionId", sessionId)
                .bind("userId", claims.userId()).bind("authVersion", claims.authVersion());
    }
}
