package com.ptssam.backendapi.domain.personas.service;

import com.ptssam.backendapi.domain.personas.dto.PersonaSetResponse;
import com.ptssam.backendapi.domain.personas.dto.PersonaSetResponse.Choice;
import com.ptssam.backendapi.domain.personas.dto.PersonaSetResponse.Member;
import com.ptssam.backendapi.domain.personas.dto.PersonaSetResponse.Specialty;
import io.r2dbc.spi.Row;
import lombok.RequiredArgsConstructor;
import org.springframework.http.HttpStatus;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.stereotype.Service;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Mono;

@Service
@RequiredArgsConstructor
public class PersonaQueryService {

    private final DatabaseClient database;

    // 소유권·최초 구성 포인터·작업 성공 여부·구성원을 같은 DB 스냅샷에서 읽는다.
    public Mono<PersonaSetResponse> getInitial(long projectId, long userId) {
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
                .all().collectList()
                .map(rows -> {
                    if (rows.isEmpty()) {
                        throw new ResponseStatusException(HttpStatus.NOT_FOUND, "프로젝트를 찾을 수 없습니다.");
                    }
                    // 다른 프로젝트 구성원이 섞였거나 생성 중이면 일부 인물만 노출하지 않는다.
                    if (rows.size() != 5 || rows.stream().anyMatch(row -> row.member() == null)) {
                        throw new ResponseStatusException(HttpStatus.CONFLICT, "최초 심사위원 구성이 준비되지 않았습니다.");
                    }
                    return new PersonaSetResponse(rows.getFirst().setId().toString(),
                            rows.stream().map(SetRow::member).toList());
                });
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

    private record SetRow(Long setId, Member member) {}
}
