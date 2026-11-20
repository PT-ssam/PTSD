package com.ptssam.backendapi.domain.personas.repository;

import com.ptssam.backendapi.domain.personas.dto.PersonaDraft;
import lombok.RequiredArgsConstructor;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.stereotype.Repository;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

@Repository
@RequiredArgsConstructor
public class PersonaRepository {
    private final DatabaseClient database;

    public record LockedProject(Long initialSetId) {}
    public record ExistingSet(long id, String jobStatus) {}
    public record Member(long projectId, PersonaDraft draft) {}

    public Mono<LockedProject> lockProject(long projectId) {
        return database.sql("""
                SELECT p.initial_persona_set_id FROM projects p
                JOIN users u ON u.id = p.user_id AND u.deleted_at IS NULL
                WHERE p.id = :project AND p.deleted_at IS NULL
                FOR UPDATE OF p FOR SHARE OF u
                """).bind("project", projectId)
                .map((row, meta) -> new LockedProject(row.get("initial_persona_set_id", Long.class))).one();
    }

    public Flux<ExistingSet> findCandidates(long projectId, Long initialSetId) {
        // 최초 구성 공개 후에는 커스텀 구성을 후보에서 제외한다. 공개 전에는 두 행만으로 모호성을 판별한다.
        var query = database.sql("""
                SELECT s.persona_set_id, j.status::text AS job_status FROM persona_sets s
                LEFT JOIN persona_generation_jobs j ON j.persona_set_id = s.persona_set_id
                WHERE s.project_id = :project AND (CAST(:initial AS bigint) IS NULL OR s.persona_set_id = :initial)
                LIMIT 2
                """).bind("project", projectId);
        query = initialSetId == null ? query.bindNull("initial", Long.class) : query.bind("initial", initialSetId);
        return query.map((row, meta) -> new ExistingSet(row.get("persona_set_id", Long.class),
                row.get("job_status", String.class))).all();
    }

    public Flux<Member> members(long setId) {
        // 프로젝트가 다른 구성원도 읽어야 손상된 구성을 재전송 성공으로 오인하지 않는다.
        return database.sql("""
                SELECT p.project_id, p.name, p.persona_position_id, p.persona_field_id, p.project_persona_specialty_id,
                       p.persona_gender_id, p.persona_affinity_id
                FROM persona_set_members m
                JOIN personas p ON p.persona_id = m.persona_id
                WHERE m.persona_set_id = :set
                """).bind("set", setId).map((row, meta) -> new Member(
                        row.get("project_id", Long.class),
                        new PersonaDraft(row.get("name", String.class), row.get("persona_position_id", Long.class),
                                row.get("persona_field_id", Long.class), row.get("project_persona_specialty_id", Long.class),
                                row.get("persona_gender_id", Long.class), row.get("persona_affinity_id", Long.class)))).all();
    }

    public Flux<Long> requiredInitialFieldIds() {
        return database.sql("""
                SELECT persona_field_id FROM persona_fields
                WHERE required_for_initial ORDER BY persona_field_id FOR SHARE
                """).mapValue(Long.class).all();
    }

    public Mono<Long> lockActiveFieldId(long projectId, PersonaDraft draft) {
        // 검증한 선택지를 커밋까지 공유 잠금으로 보호한다. 선택한 세부분야도 같은 프로젝트·분야여야 한다.
        var query = database.sql("""
                SELECT f.persona_field_id FROM persona_fields f
                JOIN persona_positions p ON p.persona_position_id = :position AND p.is_active
                JOIN persona_genders g ON g.persona_gender_id = :gender AND g.is_active
                JOIN persona_affinities a ON a.persona_affinity_id = :affinity AND a.is_active
                WHERE f.persona_field_id = :field AND f.is_active
                  AND (CAST(:specialty AS bigint) IS NULL OR EXISTS (
                      SELECT 1 FROM project_persona_specialties s
                      WHERE s.project_persona_specialty_id = :specialty AND s.project_id = :project
                        AND s.persona_field_id = f.persona_field_id AND s.is_active
                      FOR SHARE OF s))
                FOR SHARE OF f, p, g, a
                """).bind("project", projectId).bind("field", draft.fieldId()).bind("position", draft.positionId())
                .bind("gender", draft.genderId()).bind("affinity", draft.affinityId());
        return bindSpecialty(query, draft.specialtyId()).mapValue(Long.class).one();
    }

    public Mono<Long> insertPersona(long projectId, PersonaDraft draft) {
        var query = database.sql("""
                INSERT INTO personas (project_id, name, persona_position_id, persona_field_id,
                    project_persona_specialty_id, persona_gender_id, persona_affinity_id)
                VALUES (:project, :name, :position, :field, :specialty, :gender, :affinity)
                RETURNING persona_id
                """).bind("project", projectId).bind("name", draft.name()).bind("position", draft.positionId())
                .bind("field", draft.fieldId()).bind("gender", draft.genderId()).bind("affinity", draft.affinityId());
        return bindSpecialty(query, draft.specialtyId()).mapValue(Long.class).one();
    }

    private DatabaseClient.GenericExecuteSpec bindSpecialty(DatabaseClient.GenericExecuteSpec query, Long specialty) {
        return specialty == null ? query.bindNull("specialty", Long.class) : query.bind("specialty", specialty);
    }

    public Mono<Long> insertSet(long projectId) {
        return database.sql("INSERT INTO persona_sets (project_id) VALUES (:project) RETURNING persona_set_id")
                .bind("project", projectId).mapValue(Long.class).one();
    }

    public Mono<Void> insertMember(long setId, long personaId, int order) {
        return database.sql("""
                INSERT INTO persona_set_members (persona_set_id, persona_id, display_order)
                SELECT s.persona_set_id, p.persona_id, :ord
                FROM persona_sets s JOIN personas p ON p.project_id = s.project_id
                WHERE s.persona_set_id = :set AND p.persona_id = :persona
                """).bind("set", setId).bind("persona", personaId).bind("ord", order)
                .fetch().rowsUpdated()
                .flatMap(count -> count == 1 ? Mono.empty()
                        : Mono.error(new IllegalStateException("구성과 페르소나의 프로젝트가 일치해야 합니다.")));
    }

    public Mono<Void> insertPendingJob(long setId) {
        return database.sql("INSERT INTO persona_generation_jobs (persona_set_id) VALUES (:set)")
                .bind("set", setId).then();
    }
}
