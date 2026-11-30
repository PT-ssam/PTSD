package com.ptssam.backendapi.support;

import org.springframework.r2dbc.core.DatabaseClient;
import reactor.core.publisher.Mono;

public final class SessionFixtures {
    private SessionFixtures() {}

    // 인증 경합 검증용 연습 회차와 참여 위원 한 명을 저장한다.
    public static Mono<Long> readySession(DatabaseClient database, long projectId, long userId) {
        return database.sql("""
                WITH new_set AS (
                    INSERT INTO persona_sets(project_id) VALUES (:projectId) RETURNING persona_set_id
                ), new_persona AS (
                    INSERT INTO personas(project_id, name, persona_position_id, persona_field_id,
                                         persona_gender_id, persona_affinity_id)
                    SELECT :projectId, '테스트 위원', pos.persona_position_id, f.persona_field_id,
                           g.persona_gender_id, a.persona_affinity_id
                    FROM persona_positions pos, persona_fields f, persona_genders g, persona_affinities a
                    WHERE pos.code = 'PRACTITIONER' AND f.code = 'FINANCE'
                      AND g.code = 'MALE' AND a.code = 'NEUTRAL'
                    RETURNING persona_id
                ), member AS (
                    INSERT INTO persona_set_members(persona_set_id, persona_id, display_order)
                    SELECT persona_set_id, persona_id, 0 FROM new_set CROSS JOIN new_persona
                    RETURNING persona_set_id, persona_id
                ), new_session AS (
                    INSERT INTO sessions(project_id, user_id, persona_set_id)
                    SELECT :projectId, :userId, persona_set_id FROM member
                    RETURNING id, persona_set_id
                )
                INSERT INTO session_personas(session_id, persona_id)
                SELECT s.id, m.persona_id FROM new_session s JOIN member m USING (persona_set_id)
                RETURNING session_id
                """).bind("projectId", projectId).bind("userId", userId).mapValue(Long.class).one();
    }

    public static Mono<Void> removeReadySessionFixture(DatabaseClient database, long sessionId, long projectId) {
        return database.sql("DELETE FROM session_personas WHERE session_id = :id").bind("id", sessionId).then()
                .then(database.sql("DELETE FROM sessions WHERE id = :id").bind("id", sessionId).then())
                .then(database.sql("""
                        DELETE FROM persona_set_members m USING persona_sets s
                        WHERE m.persona_set_id = s.persona_set_id AND s.project_id = :id
                        """).bind("id", projectId).then())
                .then(database.sql("DELETE FROM persona_sets WHERE project_id = :id").bind("id", projectId).then())
                .then(database.sql("DELETE FROM personas WHERE project_id = :id").bind("id", projectId).then());
    }
}
