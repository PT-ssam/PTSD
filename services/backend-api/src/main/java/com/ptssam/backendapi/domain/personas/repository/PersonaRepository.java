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
    public record Member(long projectId, long personaId, int displayOrder, boolean ready, String avatarId, PersonaDraft draft, Long fieldDataId, long fieldDataQuestionVersion) {}

    public Mono<LockedProject> lockProject(long projectId) {
        return lockProject(projectId, null);
    }

    public Mono<LockedProject> lockOwnedProject(long projectId, long userId) {
        return lockProject(projectId, Long.valueOf(userId));
    }

    private Mono<LockedProject> lockProject(long projectId, Long ownerId) {
        var query = database.sql("""
                SELECT p.initial_persona_set_id FROM projects p
                JOIN users u ON u.id = p.user_id AND u.deleted_at IS NULL
                WHERE p.id = :project AND p.deleted_at IS NULL
                  AND (CAST(:owner AS bigint) IS NULL OR p.user_id = :owner)
                FOR UPDATE OF p FOR SHARE OF u
                """).bind("project", projectId);
        query = ownerId == null ? query.bindNull("owner", Long.class) : query.bind("owner", ownerId);
        return query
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

    // 구성원 FK를 참조하는 삽입과 경합하므로, 이 잠금 문장이 끝난 뒤 새 스냅샷으로 구성원을 읽는다.
    public Mono<Long> lockSourceSet(long projectId, long setId) {
        return database.sql("""
                SELECT persona_set_id FROM persona_sets
                WHERE project_id = :project AND persona_set_id = :set FOR UPDATE
                """).bind("project", projectId).bind("set", setId).mapValue(Long.class).one();
    }

    // 구성원 변경이 끝날 때까지 기다린 뒤, 다음 문장의 스냅샷에서 현재 persona_id로 상세를 조인한다.
    public Mono<Void> lockMembershipRows(long setId) {
        return database.sql("""
                SELECT persona_id FROM persona_set_members
                WHERE persona_set_id = :set ORDER BY display_order FOR SHARE
                """).bind("set", setId).mapValue(Long.class).all().then();
    }

    // 대상의 소속을 먼저 한정해 찾을 수 없는 대상과 아직 공개되지 않은 구성을 구분한다.
    public Mono<Boolean> lockRevisionSource(long projectId, long setId, Long personaId) {
        var query = database.sql("""
                SELECT EXISTS (
                    SELECT 1 FROM persona_sets src JOIN persona_generation_jobs j USING (persona_set_id)
                    WHERE src.persona_set_id = COALESCE(s.generation_source_set_id, s.persona_set_id)
                      AND src.project_id = s.project_id AND j.status = 'SUCCEEDED'
                    FOR SHARE OF j
                ) AND EXISTS (
                    SELECT 1 FROM persona_sets i JOIN persona_generation_jobs j USING (persona_set_id)
                    WHERE i.persona_set_id = pr.initial_persona_set_id AND i.project_id = pr.id
                      AND j.status = 'SUCCEEDED' FOR SHARE OF i, j
                )
                FROM projects pr JOIN persona_sets s ON s.project_id = pr.id
                WHERE pr.id = :project AND s.persona_set_id = :set
                  AND (CAST(:persona AS bigint) IS NULL OR EXISTS (
                      SELECT 1 FROM persona_set_members m JOIN personas p USING (persona_id)
                      WHERE m.persona_set_id = s.persona_set_id AND p.project_id = pr.id AND p.persona_id = :persona
                      FOR SHARE OF m, p
                  ))
                FOR SHARE OF s
                """).bind("project", projectId).bind("set", setId);
        return (personaId == null ? query.bindNull("persona", Long.class) : query.bind("persona", personaId))
                .mapValue(Boolean.class).one();
    }

    public Flux<Member> members(long setId) {
        // 프로젝트가 다른 구성원도 읽어야 손상된 구성을 재전송 성공으로 오인하지 않는다.
        return database.sql("""
                SELECT p.project_id, p.persona_id, m.display_order, m.avatar_id, p.name, p.persona_position_id, p.persona_field_id, p.project_persona_specialty_id,
                       COALESCE(
                           (SELECT array_agg(ps.project_persona_specialty_id ORDER BY ps.project_persona_specialty_id)
                            FROM persona_specialties ps WHERE ps.persona_id = p.persona_id),
                           CASE WHEN p.project_persona_specialty_id IS NULL THEN ARRAY[]::bigint[]
                                ELSE ARRAY[p.project_persona_specialty_id] END
                       ) AS specialty_ids,
                       p.persona_gender_id, p.persona_affinity_id, p.field_data_id, p.field_data_question_version,
                       COALESCE(p.prompt, '') ~ '[^[:space:]]' AND EXISTS (
                           SELECT 1 FROM prepared_questions q WHERE q.persona_id = p.persona_id FOR SHARE OF q
                       ) AS ready
                FROM persona_set_members m
                JOIN personas p ON p.persona_id = m.persona_id
                WHERE m.persona_set_id = :set
                ORDER BY m.display_order FOR SHARE OF m, p
                """).bind("set", setId).map((row, meta) -> {
                    Long[] rawIds = row.get("specialty_ids", Long[].class);
                    java.util.List<Long> ids = rawIds == null ? java.util.List.of() : java.util.Arrays.asList(rawIds);
                    return new Member(
                            row.get("project_id", Long.class), row.get("persona_id", Long.class),
                            row.get("display_order", Integer.class), row.get("ready", Boolean.class), row.get("avatar_id", String.class),
                            new PersonaDraft(row.get("name", String.class), row.get("persona_position_id", Long.class),
                                    row.get("persona_field_id", Long.class), row.get("project_persona_specialty_id", Long.class),
                                    ids, null,
                                    row.get("persona_gender_id", Long.class), row.get("persona_affinity_id", Long.class)).canonical(),
                            row.get("field_data_id", Long.class), row.get("field_data_question_version", Long.class));
                }).all();
    }

    public Mono<Long> findActiveFieldIdByCode(String code) {
        return database.sql("SELECT persona_field_id FROM persona_fields WHERE code = :code AND is_active")
                .bind("code", code).mapValue(Long.class).one();
    }

    public Mono<Long> upsertTechnologySpecialty(long projectId, long techFieldId, String name) {
        return database.sql("""
                INSERT INTO project_persona_specialties (project_id, persona_field_id, name, is_active)
                VALUES (:project, :field, :name, TRUE)
                ON CONFLICT (project_id, persona_field_id, name) WHERE is_active
                DO UPDATE SET name = EXCLUDED.name
                RETURNING project_persona_specialty_id
                """).bind("project", projectId).bind("field", techFieldId).bind("name", name)
                .mapValue(Long.class).one();
    }

    public Flux<Long> requiredInitialFieldIds() {
        return database.sql("""
                SELECT persona_field_id FROM persona_fields
                WHERE required_for_initial ORDER BY persona_field_id FOR SHARE
                """).mapValue(Long.class).all();
    }

    public Mono<Long> lockActiveFieldId(long projectId, PersonaDraft draft) {
        java.util.List<Long> specialtyIds = draft.resolvedSpecialtyIds();
        // 검증한 선택지를 커밋까지 공유 잠금으로 보호한다. 선택한 모든 세부분야도 같은 프로젝트·분야여야 한다.
        Mono<Long> base = database.sql("""
                SELECT f.persona_field_id FROM persona_fields f
                JOIN persona_positions p ON p.persona_position_id = :position AND p.is_active
                JOIN persona_genders g ON g.persona_gender_id = :gender AND g.is_active
                JOIN persona_affinities a ON a.persona_affinity_id = :affinity AND a.is_active
                WHERE f.persona_field_id = :field AND f.is_active
                FOR SHARE OF f, p, g, a
                """).bind("field", draft.fieldId()).bind("position", draft.positionId())
                .bind("gender", draft.genderId()).bind("affinity", draft.affinityId())
                .mapValue(Long.class).one();
        if (specialtyIds.isEmpty()) {
            return base;
        }
        return base.flatMap(fieldId -> Flux.fromIterable(specialtyIds)
                .concatMap(specId -> database.sql("""
                        SELECT s.project_persona_specialty_id FROM project_persona_specialties s
                        WHERE s.project_persona_specialty_id = :specialty AND s.project_id = :project
                          AND s.persona_field_id = :field AND s.is_active
                        FOR SHARE OF s
                        """).bind("specialty", specId).bind("project", projectId).bind("field", fieldId)
                        .mapValue(Long.class).one())
                .collectList()
                .filter(locked -> locked.size() == specialtyIds.size())
                .map(locked -> fieldId));
    }

    // 자료 잠금 뒤 새 SQL 스냅샷에서 분야와 최신 질문 버전을 확인한다.
    public Mono<Long> lockFieldData(long userId, long fieldId, long fieldDataId) {
        return database.sql("""
                SELECT id FROM field_data
                WHERE id = :data AND user_id = :user AND deleted_at IS NULL FOR SHARE
                """).bind("user", userId).bind("data", fieldDataId).mapValue(Long.class).one()
                .flatMap(id -> database.sql("""
                        SELECT d.question_version FROM field_data d
                        WHERE d.id = :data AND EXISTS (SELECT 1 FROM field_data_qa_items q
                            WHERE q.field_data_id = d.id AND q.persona_field_id = :field)
                        """).bind("data", id).bind("field", fieldId).mapValue(Long.class).one());
    }

    // 기존 개별 수정 요청도 같은 자료의 버전마다 별도의 결과를 갖는다.
    public Mono<Long> lockRevisionFieldDataVersion(long setId, long personaId, long fieldId) {
        return database.sql("""
                SELECT d.question_version FROM persona_set_members m
                JOIN personas p USING (persona_id)
                JOIN field_data d ON d.id = p.field_data_id
                WHERE m.persona_set_id = :set AND p.persona_id = :persona AND p.persona_field_id = :field
                FOR SHARE OF d
                """).bind("set", setId).bind("persona", personaId).bind("field", fieldId)
                .mapValue(Long.class).one();
    }

    // 질문이 끝까지 만들어진 같은 설정만 재사용한다. 현재 명단에 이미 배정한 위원은 제외한다.
    public Mono<Long> findPreparedPersona(long projectId, PersonaDraft draft, Long fieldDataId, Long[] usedIds) {
        PersonaDraft canonical = draft.canonical();
        Long[] specIds = canonical.resolvedSpecialtyIds().toArray(Long[]::new);
        var query = database.sql("""
                SELECT p.persona_id FROM personas p
                WHERE p.project_id = :project AND p.name = :name
                  AND p.persona_position_id = :position AND p.persona_field_id = :field
                  AND p.project_persona_specialty_id IS NOT DISTINCT FROM :specialty
                  AND COALESCE(
                      (SELECT array_agg(ps.project_persona_specialty_id ORDER BY ps.project_persona_specialty_id)
                       FROM persona_specialties ps WHERE ps.persona_id = p.persona_id),
                      CASE WHEN p.project_persona_specialty_id IS NULL THEN ARRAY[]::bigint[]
                           ELSE ARRAY[p.project_persona_specialty_id] END
                  ) = CAST(:specialties AS bigint[])
                  AND p.persona_gender_id = :gender AND p.persona_affinity_id = :affinity
                  AND p.field_data_id IS NOT DISTINCT FROM :data
                  AND (p.field_data_id IS NULL OR EXISTS (
                      SELECT 1 FROM field_data d WHERE d.id = p.field_data_id AND d.deleted_at IS NULL
                        AND d.question_version = p.field_data_question_version))
                  AND p.prompt ~ '[^[:space:]]'
                  AND NOT (p.persona_id = ANY(CAST(:used AS bigint[])))
                  AND EXISTS (SELECT 1 FROM prepared_questions q WHERE q.persona_id = p.persona_id)
                ORDER BY p.persona_id LIMIT 1
                """).bind("project", projectId).bind("name", canonical.name()).bind("position", canonical.positionId())
                .bind("field", canonical.fieldId()).bind("specialties", specIds)
                .bind("gender", canonical.genderId()).bind("affinity", canonical.affinityId())
                .bind("used", usedIds);
        query = fieldDataId == null ? query.bindNull("data", Long.class) : query.bind("data", fieldDataId);
        return bindSpecialty(query, canonical.specialtyId()).mapValue(Long.class).one();
    }

    public Mono<Long> insertPersona(long projectId, PersonaDraft draft) {
        return insertPersona(projectId, draft, null);
    }

    public Mono<Long> insertPersona(long projectId, PersonaDraft draft, Long fieldDataId) {
        PersonaDraft canonical = draft.canonical();
        java.util.List<Long> specialtyIds = canonical.resolvedSpecialtyIds();
        var query = database.sql("""
                INSERT INTO personas (project_id, name, persona_position_id, persona_field_id,
                    project_persona_specialty_id, persona_gender_id, persona_affinity_id, field_data_id, field_data_question_version)
                VALUES (:project, :name, :position, :field, :specialty, :gender, :affinity, :data,
                    COALESCE((SELECT question_version FROM field_data WHERE id = :data), 0))
                RETURNING persona_id
                """).bind("project", projectId).bind("name", canonical.name()).bind("position", canonical.positionId())
                .bind("field", canonical.fieldId()).bind("gender", canonical.genderId()).bind("affinity", canonical.affinityId());
        query = fieldDataId == null ? query.bindNull("data", Long.class) : query.bind("data", fieldDataId);
        return bindSpecialty(query, canonical.specialtyId()).mapValue(Long.class).one()
                .flatMap(personaId -> {
                    if (specialtyIds.isEmpty()) return Mono.just(personaId);
                    return Flux.fromIterable(specialtyIds)
                            .concatMap(specId -> database.sql("""
                                    INSERT INTO persona_specialties (persona_id, project_id, persona_field_id, project_persona_specialty_id)
                                    VALUES (:persona, :project, :field, :specialty)
                                    ON CONFLICT (persona_id, project_persona_specialty_id) DO NOTHING
                                    """).bind("persona", personaId).bind("project", projectId)
                                    .bind("field", canonical.fieldId()).bind("specialty", specId)
                                    .then())
                            .then(Mono.just(personaId));
                });
    }

    private DatabaseClient.GenericExecuteSpec bindSpecialty(DatabaseClient.GenericExecuteSpec query, Long specialty) {
        return specialty == null ? query.bindNull("specialty", Long.class) : query.bind("specialty", specialty);
    }

    public Mono<Long> insertSet(long projectId, byte[] revisionKey) {
        var insert = database.sql("""
                INSERT INTO persona_sets (project_id, revision_key) VALUES (:project, :key) RETURNING persona_set_id
                """).bind("project", projectId);
        return (revisionKey == null ? insert.bindNull("key", byte[].class) : insert.bind("key", revisionKey))
                .mapValue(Long.class).one();
    }

    public Mono<Void> insertMember(long setId, long personaId, int order) {
        return insertMember(setId, personaId, order, null);
    }

    public Mono<Void> insertMember(long setId, long personaId, int order, String avatarId) {
        var query = database.sql("""
                INSERT INTO persona_set_members (persona_set_id, persona_id, display_order, avatar_id)
                SELECT s.persona_set_id, p.persona_id, :ord, :avatar
                FROM persona_sets s JOIN personas p ON p.project_id = s.project_id
                WHERE s.persona_set_id = :set AND p.persona_id = :persona
                """).bind("set", setId).bind("persona", personaId).bind("ord", order);
        return (avatarId == null ? query.bindNull("avatar", String.class) : query.bind("avatar", avatarId))
                .fetch().rowsUpdated()
                .flatMap(count -> count == 1 ? Mono.empty()
                        : Mono.error(new IllegalStateException("구성과 페르소나의 프로젝트가 일치해야 합니다.")));
    }

    // 필드 순서와 SQL 타입을 고정해 이름·숫자·null을 서로 구별한다. 0~1개는 기존 해시와 100% 호환하고, 2개 이상만 다중 목록을 포함한다.
    public Mono<byte[]> revisionKey(long sourceSetId, Long sourcePersonaId, PersonaDraft draft) {
        PersonaDraft canonical = draft.canonical();
        java.util.List<Long> ids = canonical.resolvedSpecialtyIds();
        if (ids.size() <= 1) {
            var query = database.sql("""
                    SELECT pg_catalog.sha256(convert_to(CAST(jsonb_build_array(
                        CAST(:sourceSet AS bigint), CAST(:sourcePersona AS bigint),
                        CAST(:name AS text), CAST(:position AS bigint), CAST(:field AS bigint),
                        CAST(:specialty AS bigint), CAST(:gender AS bigint), CAST(:affinity AS bigint)
                    ) AS text), 'UTF8'))
                    """).bind("sourceSet", sourceSetId)
                    .bind("name", canonical.name()).bind("position", canonical.positionId()).bind("field", canonical.fieldId())
                    .bind("gender", canonical.genderId()).bind("affinity", canonical.affinityId());
            query = sourcePersonaId == null ? query.bindNull("sourcePersona", Long.class)
                    : query.bind("sourcePersona", sourcePersonaId);
            return bindSpecialty(query, canonical.specialtyId()).mapValue(byte[].class).one();
        }
        String specsKey = ids.stream().map(String::valueOf)
                .collect(java.util.stream.Collectors.joining(","));
        var query = database.sql("""
                SELECT pg_catalog.sha256(convert_to(CAST(jsonb_build_array(
                    CAST(:sourceSet AS bigint), CAST(:sourcePersona AS bigint),
                    CAST(:name AS text), CAST(:position AS bigint), CAST(:field AS bigint),
                    CAST(:specialty AS bigint), CAST(:specialties AS text),
                    CAST(:gender AS bigint), CAST(:affinity AS bigint)
                ) AS text), 'UTF8'))
                """).bind("sourceSet", sourceSetId)
                .bind("name", canonical.name()).bind("position", canonical.positionId()).bind("field", canonical.fieldId())
                .bind("specialties", specsKey)
                .bind("gender", canonical.genderId()).bind("affinity", canonical.affinityId());
        query = sourcePersonaId == null ? query.bindNull("sourcePersona", Long.class)
                : query.bind("sourcePersona", sourcePersonaId);
        return bindSpecialty(query, canonical.specialtyId()).mapValue(byte[].class).one();
    }

    // 기존 단일 수정 키와 구분하며, JSON 배열의 명단 순서도 재전송 키에 포함한다.
    public Mono<byte[]> bulkRevisionKey(long setId, String rosterJson) {
        return database.sql("""
                SELECT pg_catalog.sha256(convert_to(jsonb_build_array('bulk'::text,
                    CAST(:set AS bigint), CAST(:members AS jsonb))::text, 'UTF8'))
                """).bind("set", setId).bind("members", rosterJson)
                .mapValue(byte[].class).one();
    }

    public Mono<byte[]> avatarRevisionKey(long setId, long personaId, String avatarId) {
        return database.sql("""
                SELECT pg_catalog.sha256(convert_to(jsonb_build_array('avatar'::text,
                    CAST(:set AS bigint), CAST(:persona AS bigint), CAST(:avatar AS text))::text, 'UTF8'))
                """).bind("set", setId).bind("persona", personaId).bind("avatar", avatarId)
                .mapValue(byte[].class).one();
    }

    public Mono<String> lockAvatar(String avatarId) {
        return database.sql("SELECT avatar_id FROM persona_avatars WHERE avatar_id = :avatar FOR SHARE")
                .bind("avatar", avatarId).mapValue(String.class).one();
    }

    public Mono<Long> insertAvatarSet(long projectId, long sourceSetId, byte[] key) {
        return database.sql("""
                INSERT INTO persona_sets (project_id, revision_key, generation_source_set_id)
                SELECT project_id, :key, COALESCE(generation_source_set_id, persona_set_id)
                FROM persona_sets WHERE project_id = :project AND persona_set_id = :source
                RETURNING persona_set_id
                """).bind("project", projectId).bind("source", sourceSetId).bind("key", key)
                .mapValue(Long.class).one();
    }

    public Mono<Long> findRevision(long projectId, byte[] revisionKey) {
        return database.sql("""
                SELECT persona_set_id FROM persona_sets WHERE project_id = :project AND revision_key = :key
                """).bind("project", projectId).bind("key", revisionKey).mapValue(Long.class).one();
    }

    public Mono<Void> insertPendingJob(long setId) {
        return database.sql("INSERT INTO persona_generation_jobs (persona_set_id) VALUES (:set)")
                .bind("set", setId).then();
    }
}
