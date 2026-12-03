package com.ptssam.backendapi.domain.personas.repository;

import com.ptssam.backendapi.domain.projects.service.PreparationProgressReader;
import com.ptssam.backendapi.domain.projects.dto.ProgressRead;
import com.ptssam.backendapi.domain.personas.dto.PersonaAvatarResponse;
import com.ptssam.backendapi.domain.personas.dto.PersonaSetStatusResponse;
import com.ptssam.backendapi.domain.personas.dto.PersonaSetResponse.Choice;
import com.ptssam.backendapi.domain.personas.dto.PersonaSetResponse.Member;
import com.ptssam.backendapi.domain.personas.dto.PersonaSetResponse.Specialty;
import com.ptssam.backendapi.domain.personas.dto.ProjectPersonaSpecialtyRow;
import io.r2dbc.spi.Row;
import lombok.RequiredArgsConstructor;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.stereotype.Repository;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

import java.util.List;

@Repository
@RequiredArgsConstructor
public class PersonaQueryRepository {
    private final DatabaseClient database;

    // 소유 프로젝트에 선택지가 없을 때도 프로젝트 행을 남겨 404와 구분한다.
    public Flux<ProjectPersonaSpecialtyRow> findOwnedSpecialties(long projectId, long userId) {
        return database.sql("""
                SELECT f.code AS field_code, s.project_persona_specialty_id AS specialty_id, s.name
                FROM projects p
                JOIN users u ON u.id = p.user_id AND u.deleted_at IS NULL
                LEFT JOIN (project_persona_specialties s
                    JOIN persona_fields f ON f.persona_field_id = s.persona_field_id AND f.is_active)
                    ON s.project_id = p.id AND s.is_active
                WHERE p.id = :projectId AND p.user_id = :userId AND p.deleted_at IS NULL
                ORDER BY f.persona_field_id, s.project_persona_specialty_id
                """).bind("projectId", projectId).bind("userId", userId)
                .map((row, metadata) -> new ProjectPersonaSpecialtyRow(row.get("field_code", String.class),
                        row.get("specialty_id", Long.class), row.get("name", String.class)))
                .all();
    }

    public Flux<Choice> findFields() {
        return activeChoices("SELECT persona_field_id AS id, code, name FROM persona_fields WHERE is_active ORDER BY id");
    }

    public Flux<Choice> findPositions() {
        return activeChoices("SELECT persona_position_id AS id, code, name FROM persona_positions WHERE is_active ORDER BY id");
    }

    public Flux<Choice> findGenders() {
        return activeChoices("SELECT persona_gender_id AS id, code, name FROM persona_genders WHERE is_active ORDER BY id");
    }

    public Flux<Choice> findAffinities() {
        return activeChoices("SELECT persona_affinity_id AS id, code, name FROM persona_affinities WHERE is_active ORDER BY id");
    }

    private Flux<Choice> activeChoices(String sql) {
        return database.sql(sql).map((row, meta) -> new Choice(row.get("id", Long.class).toString(),
                row.get("code", String.class), row.get("name", String.class))).all();
    }

    public Flux<PersonaAvatarResponse> findAvatars() {
        return database.sql("""
                SELECT avatar_id, gender_code, age_group, voice_pack_id
                FROM persona_avatars
                ORDER BY avatar_id
                """).map((row, meta) -> new PersonaAvatarResponse(row.get("avatar_id", String.class),
                row.get("gender_code", String.class),
                row.get("age_group", String.class), row.get("voice_pack_id", String.class))).all();
    }

    private static final String MEMBER_COLUMNS = """
                m.display_order, m.avatar_id, p.persona_id, p.name, p.field_data_id::text, fd.title AS field_data_title,
                       pos.persona_position_id, pos.code AS position_code, pos.name AS position_name,
                       f.persona_field_id, f.code AS field_code, f.name AS field_name,
                       sp.project_persona_specialty_id, sp.name AS specialty_name,
                       (SELECT array_agg(sps.project_persona_specialty_id ORDER BY sps.project_persona_specialty_id)
                        FROM persona_specialties ps
                        JOIN project_persona_specialties sps USING (project_persona_specialty_id)
                        WHERE ps.persona_id = p.persona_id) AS specialty_ids,
                       (SELECT array_agg(sps.name ORDER BY sps.project_persona_specialty_id)
                        FROM persona_specialties ps
                        JOIN project_persona_specialties sps USING (project_persona_specialty_id)
                        WHERE ps.persona_id = p.persona_id) AS specialty_names,
                       g.persona_gender_id, g.code AS gender_code, g.name AS gender_name,
                       a.persona_affinity_id, a.code AS affinity_code, a.name AS affinity_name
                """;

    private static final String CHOICE_JOINS = """
                LEFT JOIN field_data fd ON fd.id = p.field_data_id
                LEFT JOIN persona_positions pos ON pos.persona_position_id = p.persona_position_id
                LEFT JOIN persona_fields f ON f.persona_field_id = p.persona_field_id
                LEFT JOIN project_persona_specialties sp ON sp.project_persona_specialty_id = p.project_persona_specialty_id
                LEFT JOIN persona_genders g ON g.persona_gender_id = p.persona_gender_id
                LEFT JOIN persona_affinities a ON a.persona_affinity_id = p.persona_affinity_id
                """;

    public Mono<ProgressRead<PersonaSetStatusResponse>> findOwnedSetStatus(long projectId, long userId, long personaSetId) {
        return database.sql("""
                SELECT s.persona_set_id, j.persona_generation_job_id, j.attempt_no, j.status::text AS generation_status,
                       CASE WHEN j.status = 'FAILED' THEN j.error_code END AS error_code
                FROM persona_sets s
                JOIN projects p ON p.id = s.project_id AND p.deleted_at IS NULL
                JOIN users u ON u.id = p.user_id AND u.deleted_at IS NULL
                LEFT JOIN persona_sets src ON src.project_id = s.project_id
                     AND src.persona_set_id = COALESCE(s.generation_source_set_id, s.persona_set_id)
                LEFT JOIN persona_generation_jobs j ON j.persona_set_id = src.persona_set_id
                WHERE s.persona_set_id = :set AND s.project_id = :project AND p.user_id = :owner
                """).bind("set", personaSetId).bind("project", projectId).bind("owner", userId)
                .map((row, metadata) -> {
                    String id = row.get("persona_set_id", Long.class).toString();
                    String status = row.get("generation_status", String.class);
                    String error = row.get("error_code", String.class);
                    var job = row.get("persona_generation_job_id", java.util.UUID.class);
                    String trackingKey = job == null ? null : PreparationProgressReader.questionTrackingKey(job,
                            row.get("attempt_no", Integer.class));
                    String key = "PENDING".equals(status) || "DISPATCHED".equals(status)
                            ? "ptssam:prep:" + trackingKey : null;
                    return new ProgressRead<PersonaSetStatusResponse>(key, percent -> new PersonaSetStatusResponse(id,
                            status, error, "SUCCEEDED".equals(status) ? Integer.valueOf(100) : percent, trackingKey));
                })
                .one();
    }

    // LEFT JOIN은 소유한 프로젝트에 공개 구성이 없어도 한 행을 남긴다(404와 409 구분).
    public Flux<SetRow> findInitialMembers(long projectId, long userId) {
        return database.sql("""
                SELECT ps.persona_set_id, """ + MEMBER_COLUMNS + """
                FROM projects pr
                JOIN users u ON u.id = pr.user_id AND u.deleted_at IS NULL
                LEFT JOIN persona_sets ps ON ps.persona_set_id = pr.initial_persona_set_id AND ps.project_id = pr.id
                LEFT JOIN persona_generation_jobs j ON j.persona_set_id = ps.persona_set_id AND j.status = 'SUCCEEDED'
                LEFT JOIN persona_set_members m ON m.persona_set_id = j.persona_set_id
                LEFT JOIN personas p ON p.persona_id = m.persona_id AND p.project_id = pr.id
                                     AND p.prompt ~ '[^[:space:]]'
                """ + CHOICE_JOINS + """
                WHERE pr.id = :projectId AND pr.user_id = :userId AND pr.deleted_at IS NULL
                ORDER BY m.display_order
                """)
                .bind("projectId", projectId)
                .bind("userId", userId)
                .map((row, metadata) -> new SetRow(row.get("persona_set_id", Long.class), member(row)))
                .all();
    }

    // 확인으로 저장한 구성의 실제 위원 ID와 자료 연결을 조회한다.
    public Flux<SetRow> findOwnedSetMembers(long projectId, long userId, long setId) {
        return database.sql("""
                SELECT ps.persona_set_id, """ + MEMBER_COLUMNS + """
                FROM persona_sets ps
                JOIN projects pr ON pr.id = ps.project_id AND pr.user_id = :userId AND pr.deleted_at IS NULL
                JOIN users u ON u.id = pr.user_id AND u.deleted_at IS NULL
                LEFT JOIN persona_set_members m ON m.persona_set_id = ps.persona_set_id
                LEFT JOIN personas p ON p.persona_id = m.persona_id AND p.project_id = pr.id
                """ + CHOICE_JOINS + """
                WHERE pr.id = :projectId AND ps.persona_set_id = :setId
                ORDER BY m.display_order
                """).bind("projectId", projectId).bind("userId", userId).bind("setId", setId)
                .map((row, metadata) -> new SetRow(row.get("persona_set_id", Long.class), member(row))).all();
    }

    // 회차를 한 건 먼저 선택한 뒤 그 회차의 구성원 전체에 참여 여부를 붙인다.
    public Flux<SessionMemberRow> findSessionMembers(long projectId, long userId, Long sessionId) {
        String selection = sessionId == null
                ? "AND s.status <> 'CANCELLED' AND s.started_at IS NOT NULL ORDER BY s.started_at DESC, s.id DESC LIMIT 1"
                : "AND s.id = :sessionId";
        var query = database.sql("""
                WITH selected AS (
                    SELECT s.id, s.project_id, s.persona_set_id, s.mode
                    FROM sessions s
                    JOIN projects pr ON pr.id = s.project_id AND pr.user_id = s.user_id AND pr.deleted_at IS NULL
                    JOIN users u ON u.id = pr.user_id AND u.deleted_at IS NULL
                    WHERE s.project_id = :projectId AND s.user_id = :userId
                """ + selection + """
                )
                SELECT s.id AS session_id, ps.persona_set_id, s.mode = 'REAL' AS real_mode,
                       roster.participant_count, actual.persona_id IS NOT NULL AS participated,
                """ + MEMBER_COLUMNS + """
                FROM selected s
                CROSS JOIN LATERAL (
                    SELECT count(*) AS participant_count FROM session_personas WHERE session_id = s.id
                ) roster
                LEFT JOIN persona_sets ps ON ps.persona_set_id = s.persona_set_id AND ps.project_id = s.project_id
                LEFT JOIN persona_set_members m ON m.persona_set_id = ps.persona_set_id
                LEFT JOIN personas p ON p.persona_id = m.persona_id AND p.project_id = s.project_id
                LEFT JOIN session_personas actual ON actual.session_id = s.id AND actual.persona_id = p.persona_id
                """ + CHOICE_JOINS + """
                ORDER BY m.display_order
                """).bind("projectId", projectId).bind("userId", userId);
        if (sessionId != null) query = query.bind("sessionId", sessionId);
        return query.map((row, metadata) -> new SessionMemberRow(row.get("session_id", Long.class),
                row.get("persona_set_id", Long.class), member(row), row.get("participated", Boolean.class),
                row.get("participant_count", Long.class), row.get("real_mode", Boolean.class))).all();
    }

    public Flux<SessionMemberRow> findSessionMembersBySessionIds(long projectId, long userId, List<Long> sessionIds) {
        if (sessionIds == null || sessionIds.isEmpty()) return Flux.empty();
        return database.sql("""
                WITH selected AS (
                    SELECT s.id, s.project_id, s.persona_set_id, s.mode
                    FROM sessions s
                    JOIN projects pr ON pr.id = s.project_id AND pr.user_id = s.user_id AND pr.deleted_at IS NULL
                    JOIN users u ON u.id = pr.user_id AND u.deleted_at IS NULL
                    WHERE s.project_id = :projectId AND s.user_id = :userId AND s.id = ANY(:sessionIds)
                )
                SELECT s.id AS session_id, ps.persona_set_id, s.mode = 'REAL' AS real_mode,
                       roster.participant_count, actual.persona_id IS NOT NULL AS participated,
                """ + MEMBER_COLUMNS + """
                FROM selected s
                CROSS JOIN LATERAL (
                    SELECT count(*) AS participant_count FROM session_personas WHERE session_id = s.id
                ) roster
                LEFT JOIN persona_sets ps ON ps.persona_set_id = s.persona_set_id AND ps.project_id = s.project_id
                LEFT JOIN persona_set_members m ON m.persona_set_id = ps.persona_set_id
                LEFT JOIN personas p ON p.persona_id = m.persona_id AND p.project_id = s.project_id
                LEFT JOIN session_personas actual ON actual.session_id = s.id AND actual.persona_id = p.persona_id
                """ + CHOICE_JOINS + """
                ORDER BY s.id, m.display_order
                """)
                .bind("projectId", projectId)
                .bind("userId", userId)
                .bind("sessionIds", sessionIds.toArray(Long[]::new))
                .map((row, metadata) -> new SessionMemberRow(row.get("session_id", Long.class),
                        row.get("persona_set_id", Long.class), member(row), row.get("participated", Boolean.class),
                        row.get("participant_count", Long.class), row.get("real_mode", Boolean.class))).all();
    }

    public record SessionMemberRow(long sessionId, Long setId, Member member, boolean participated,
                                   long participantCount, boolean realMode) {}

    private static Member member(Row row) {
        Long id = row.get("persona_id", Long.class);
        if (id == null) return null;
        Long[] specIds = row.get("specialty_ids", Long[].class);
        String[] specNames = row.get("specialty_names", String[].class);
        java.util.List<Specialty> specialties = new java.util.ArrayList<>();
        if (specIds != null && specNames != null) {
            for (int i = 0; i < Math.min(specIds.length, specNames.length); i++) {
                if (specIds[i] != null) specialties.add(new Specialty(specIds[i].toString(), specNames[i]));
            }
        }
        Long specialtyId = row.get("project_persona_specialty_id", Long.class);
        Specialty primary = !specialties.isEmpty() ? specialties.getFirst()
                : (specialtyId == null ? null : new Specialty(specialtyId.toString(), row.get("specialty_name", String.class)));
        if (specialties.isEmpty() && primary != null) {
            specialties.add(primary);
        }
        return new Member(id.toString(), row.get("name", String.class), row.get("display_order", Integer.class),
                choice(row, "position"), choice(row, "field"), primary, java.util.List.copyOf(specialties),
                choice(row, "gender"), choice(row, "affinity"), row.get("avatar_id", String.class),
                row.get("field_data_id", String.class), row.get("field_data_title", String.class));
    }

    private static Choice choice(Row row, String kind) {
        return new Choice(row.get("persona_" + kind + "_id", Long.class).toString(),
                row.get(kind + "_code", String.class), row.get(kind + "_name", String.class));
    }

    public record SetRow(Long setId, Member member) {}
}
