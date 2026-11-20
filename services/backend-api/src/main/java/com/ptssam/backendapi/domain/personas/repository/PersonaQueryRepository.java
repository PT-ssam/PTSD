package com.ptssam.backendapi.domain.personas.repository;

import com.ptssam.backendapi.domain.personas.dto.PersonaSetResponse.Choice;
import com.ptssam.backendapi.domain.personas.dto.PersonaSetResponse.Member;
import com.ptssam.backendapi.domain.personas.dto.PersonaSetResponse.Specialty;
import io.r2dbc.spi.Row;
import lombok.RequiredArgsConstructor;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.stereotype.Repository;
import reactor.core.publisher.Flux;

@Repository
@RequiredArgsConstructor
public class PersonaQueryRepository {
    private final DatabaseClient database;

    // LEFT JOIN은 소유한 프로젝트에 공개 구성이 없어도 한 행을 남긴다(404와 409 구분).
    public Flux<SetRow> findInitialMembers(long projectId, long userId) {
        return database.sql("""
                SELECT ps.persona_set_id, m.display_order, p.persona_id, p.name,
                       pos.persona_position_id, pos.code AS position_code, pos.name AS position_name,
                       f.persona_field_id, f.code AS field_code, f.name AS field_name,
                       sp.project_persona_specialty_id, sp.name AS specialty_name,
                       g.persona_gender_id, g.code AS gender_code, g.name AS gender_name,
                       a.persona_affinity_id, a.code AS affinity_code, a.name AS affinity_name
                FROM projects pr
                JOIN users u ON u.id = pr.user_id AND u.deleted_at IS NULL
                LEFT JOIN persona_sets ps ON ps.persona_set_id = pr.initial_persona_set_id AND ps.project_id = pr.id
                LEFT JOIN persona_generation_jobs j ON j.persona_set_id = ps.persona_set_id AND j.status = 'SUCCEEDED'
                LEFT JOIN persona_set_members m ON m.persona_set_id = j.persona_set_id
                LEFT JOIN personas p ON p.persona_id = m.persona_id AND p.project_id = pr.id
                                     AND p.prompt ~ '[^[:space:]]'
                LEFT JOIN persona_positions pos ON pos.persona_position_id = p.persona_position_id
                LEFT JOIN persona_fields f ON f.persona_field_id = p.persona_field_id
                LEFT JOIN project_persona_specialties sp ON sp.project_persona_specialty_id = p.project_persona_specialty_id
                LEFT JOIN persona_genders g ON g.persona_gender_id = p.persona_gender_id
                LEFT JOIN persona_affinities a ON a.persona_affinity_id = p.persona_affinity_id
                WHERE pr.id = :projectId AND pr.user_id = :userId AND pr.deleted_at IS NULL
                ORDER BY m.display_order
                """)
                .bind("projectId", projectId)
                .bind("userId", userId)
                .map((row, metadata) -> new SetRow(row.get("persona_set_id", Long.class), member(row)))
                .all();
    }

    private static Member member(Row row) {
        Long id = row.get("persona_id", Long.class);
        if (id == null) return null;
        Long specialtyId = row.get("project_persona_specialty_id", Long.class);
        Specialty specialty = specialtyId == null ? null
                : new Specialty(specialtyId.toString(), row.get("specialty_name", String.class));
        return new Member(id.toString(), row.get("name", String.class), row.get("display_order", Integer.class),
                choice(row, "position"), choice(row, "field"), specialty, choice(row, "gender"), choice(row, "affinity"));
    }

    private static Choice choice(Row row, String kind) {
        return new Choice(row.get("persona_" + kind + "_id", Long.class).toString(),
                row.get(kind + "_code", String.class), row.get(kind + "_name", String.class));
    }

    public record SetRow(Long setId, Member member) {}
}
