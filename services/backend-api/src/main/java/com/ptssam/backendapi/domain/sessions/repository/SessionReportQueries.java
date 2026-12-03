package com.ptssam.backendapi.domain.sessions.repository;

final class SessionReportQueries {
    private SessionReportQueries() {}

    static final String OWNED_PROJECT = """
            SELECT p.id
            FROM projects p
            JOIN users u ON u.id = p.user_id AND u.deleted_at IS NULL AND u.auth_version = :authVersion
            WHERE p.user_id = :userId AND p.deleted_at IS NULL
            """;

    static final String OWNED_REPORT = """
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

    static final String MATCHED_QUESTION = OWNED_REPORT + """
                , matched AS (
                    SELECT id, jsonb_path_query_array(report, '$.questions[*] ? (@.questionRef == $ref)',
                        jsonb_build_object('ref', CAST(:questionRef AS text))) AS questions
                    FROM owned
                )
                """;
}
