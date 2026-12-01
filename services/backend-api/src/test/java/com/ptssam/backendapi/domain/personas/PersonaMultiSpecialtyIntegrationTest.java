package com.ptssam.backendapi.domain.personas;

import com.ptssam.backendapi.domain.personas.dto.PersonaDraft;
import com.ptssam.backendapi.domain.personas.dto.SavePersonaSetRequest;
import com.ptssam.backendapi.domain.personas.dto.TechnologySpecialtyDraft;
import com.ptssam.backendapi.domain.personas.repository.PersonaDispatchRepository;
import com.ptssam.backendapi.domain.personas.service.PersonaQueryService;
import com.ptssam.backendapi.domain.personas.service.PersonaService;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.http.HttpStatus;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.TestPropertySource;
import org.springframework.web.server.ResponseStatusException;

import java.time.Duration;
import java.util.List;
import java.util.UUID;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

@SpringBootTest
@ActiveProfiles({"local", "test"})
@TestPropertySource("classpath:application-test.properties")
@DisplayName("[BE] PTSD-272 3단위 · 다중 세부분야 초안 저장·편집·AI 쉼표 전송")
class PersonaMultiSpecialtyIntegrationTest {

    private static final Duration TIMEOUT = Duration.ofSeconds(10);

    @Autowired DatabaseClient database;
    @Autowired PersonaService personaService;
    @Autowired PersonaQueryService personaQueryService;
    @Autowired PersonaDispatchRepository dispatchRepository;

    private Long userId;
    private Long projectId;

    @BeforeEach
    void setUp() {
        userId = database.sql("""
                INSERT INTO users (email, password, name, role)
                VALUES (:email, 'hash', '유닛3테스터', 'USER') RETURNING id
                """).bind("email", "u3-" + UUID.randomUUID() + "@ptsd.demo")
                .mapValue(Long.class).one().block(TIMEOUT);
        projectId = database.sql("INSERT INTO projects (user_id, title, status) VALUES (:u, '유닛3프로젝트', 'PROCESSING') RETURNING id")
                .bind("u", userId).mapValue(Long.class).one().block(TIMEOUT);
        database.sql("""
                INSERT INTO project_document_jobs (project_id, status, files)
                VALUES (:p, 'SUCCEEDED', '[]'::jsonb)
                """).bind("p", projectId).then().block(TIMEOUT);
    }

    @AfterEach
    void tearDown() {
        if (projectId != null) {
            database.sql("DELETE FROM questions WHERE persona_id IN (SELECT persona_id FROM personas WHERE project_id = :p)").bind("p", projectId).then().block(TIMEOUT);
            database.sql("UPDATE projects SET initial_persona_set_id = NULL WHERE id = :p").bind("p", projectId).then().block(TIMEOUT);
            database.sql("DELETE FROM persona_generation_jobs WHERE persona_set_id IN (SELECT persona_set_id FROM persona_sets WHERE project_id = :p)").bind("p", projectId).then().block(TIMEOUT);
            database.sql("DELETE FROM persona_set_members WHERE persona_set_id IN (SELECT persona_set_id FROM persona_sets WHERE project_id = :p)").bind("p", projectId).then().block(TIMEOUT);
            database.sql("DELETE FROM persona_sets WHERE project_id = :p").bind("p", projectId).then().block(TIMEOUT);
            database.sql("DELETE FROM personas WHERE project_id = :p").bind("p", projectId).then().block(TIMEOUT);
            database.sql("DELETE FROM project_document_jobs WHERE project_id = :p").bind("p", projectId).then().block(TIMEOUT);
            database.sql("DELETE FROM projects WHERE id = :p").bind("p", projectId).then().block(TIMEOUT);
        }
        if (userId != null) {
            database.sql("DELETE FROM field_data_qa_items WHERE field_data_id IN (SELECT id FROM field_data WHERE user_id = :u)").bind("u", userId).then().block(TIMEOUT);
            database.sql("DELETE FROM field_data WHERE user_id = :u").bind("u", userId).then().block(TIMEOUT);
            database.sql("DELETE FROM users WHERE id = :u").bind("u", userId).then().block(TIMEOUT);
        }
    }

    @Test
    @DisplayName("초안 저장 시 기술 후보 upsert·다중 연결·멱등 재전송·쉼표 AI 요청·순서 무관 편집이 동작한다")
    void registersTechSpecialtiesAndHandlesOrderInvariantMultiSpecialtyEdits() {
        long posId = idOf("SELECT persona_position_id FROM persona_positions WHERE code = 'PRACTITIONER'");
        long genderId = idOf("SELECT persona_gender_id FROM persona_genders WHERE code = 'MALE'");
        long affId = idOf("SELECT persona_affinity_id FROM persona_affinities WHERE code = 'NEUTRAL'");
        List<Long> requiredFields = database.sql("""
                SELECT persona_field_id FROM persona_fields WHERE required_for_initial ORDER BY persona_field_id
                """).mapValue(Long.class).all().collectList().block(TIMEOUT);
        long techFieldId = idOf("SELECT persona_field_id FROM persona_fields WHERE code = 'TECHNOLOGY'");

        List<TechnologySpecialtyDraft> techSpecs = List.of(
                new TechnologySpecialtyDraft("tech-1", "인증·권한 설계"),
                new TechnologySpecialtyDraft("tech-2", "데이터 이관 검증")
        );

        List<PersonaDraft> drafts = requiredFields.stream().map(fid -> {
            if (fid == techFieldId) {
                return new PersonaDraft("기술 위원", posId, fid, null, List.of(), List.of("tech-1", "tech-2"), genderId, affId);
            }
            List<Long> specs = specialtyIds(projectId, fid);
            return new PersonaDraft("위원-" + fid, posId, fid, null, specs.subList(0, Math.min(2, specs.size())), List.of(), genderId, affId);
        }).toList();

        // 1. 최초 초안 등록 + 2. 동일 내용 재전송 멱등성 확인
        Long setId = personaService.registerInitialSet(projectId, drafts, techSpecs).block(TIMEOUT);
        Long replayedSetId = personaService.registerInitialSet(projectId, drafts, techSpecs).block(TIMEOUT);
        assertThat(replayedSetId).isEqualTo(setId);

        // 3. AI 질문 생성 dispatch payload에 쉼표로 연결된 specialty 포함 확인
        var claims = dispatchRepository.claimDue(10, 3, Duration.ofSeconds(30), Duration.ofSeconds(30))
                .collectList().block(TIMEOUT);
        assertThat(claims).anySatisfy(c -> assertThat(c.body()).contains("인증·권한 설계, 데이터 이관 검증"));

        // 4. 최초 구성 공개 상태로 전환 후 편집 테스트
        database.sql("UPDATE personas SET prompt = '프롬프트' WHERE project_id = :p").bind("p", projectId).then().block(TIMEOUT);
        database.sql("""
                INSERT INTO questions (persona_id, question_text, priority)
                SELECT persona_id, '질문', 1 FROM personas WHERE project_id = :p
                """).bind("p", projectId).then().block(TIMEOUT);
        database.sql("UPDATE persona_generation_jobs SET status = 'SUCCEEDED', completed_at = CURRENT_TIMESTAMP WHERE persona_set_id = :s").bind("s", setId).then().block(TIMEOUT);
        database.sql("UPDATE projects SET initial_persona_set_id = :s, status = 'READY' WHERE id = :p")
                .bind("s", setId).bind("p", projectId).then().block(TIMEOUT);

        var initialSet = personaQueryService.getInitial(projectId, userId).block(TIMEOUT);
        var techMember = initialSet.personas().stream()
                .filter(m -> "TECHNOLOGY".equals(m.field().code())).findFirst().orElseThrow();
        assertThat(techMember.specialties()).hasSize(2);
        List<Long> techIds = techMember.specialties().stream().map(s -> Long.valueOf(s.id())).toList();

        // 5. 선택 순서만 뒤집어서 저장하면 변경 없음(created=false, 같은 setId 반환)
        List<SavePersonaSetRequest.Member> reorderedMembers = initialSet.personas().stream().map(m -> {
            long pid = Long.parseLong(m.personaId());
            if ("TECHNOLOGY".equals(m.field().code())) {
                var reorderedDraft = new PersonaDraft(m.name(), Long.parseLong(m.position().id()),
                        Long.parseLong(m.field().id()), null, List.of(techIds.get(1), techIds.get(0)), null,
                        Long.parseLong(m.gender().id()), Long.parseLong(m.affinity().id()));
                return new SavePersonaSetRequest.Member(pid, reorderedDraft, m.avatarId());
            }
            return new SavePersonaSetRequest.Member(pid, null, m.avatarId());
        }).toList();
        var noChangeRev = personaService.saveSet(projectId, userId, new SavePersonaSetRequest(setId, reorderedMembers)).block(TIMEOUT);
        assertThat(noChangeRev.created()).isFalse();
        assertThat(noChangeRev.setId()).isEqualTo(setId);

        // 6. 세부분야 0개([]) 저장 시 400 거절
        List<SavePersonaSetRequest.Member> emptySpecMembers = initialSet.personas().stream().map(m -> {
            long pid = Long.parseLong(m.personaId());
            if ("TECHNOLOGY".equals(m.field().code())) {
                var emptyDraft = new PersonaDraft(m.name(), Long.parseLong(m.position().id()),
                        Long.parseLong(m.field().id()), null, List.of(), null,
                        Long.parseLong(m.gender().id()), Long.parseLong(m.affinity().id()));
                return new SavePersonaSetRequest.Member(pid, emptyDraft, m.avatarId());
            }
            return new SavePersonaSetRequest.Member(pid, null, m.avatarId());
        }).toList();
        assertThatThrownBy(() -> personaService.saveSet(projectId, userId, new SavePersonaSetRequest(setId, emptySpecMembers)).block(TIMEOUT))
                .isInstanceOf(ResponseStatusException.class)
                .extracting(e -> ((ResponseStatusException) e).getStatusCode())
                .isEqualTo(HttpStatus.BAD_REQUEST);

        // 7. 다중 세부분야 + 현장데이터(fieldDataId) 동시 저장 -> dispatch payload에 둘 다 포함 + 조회 확인
        long techId = Long.parseLong(techMember.field().id());
        long fieldDataId = database.sql("""
                INSERT INTO field_data (user_id, title) VALUES (:u, '기술 현장 Q&A') RETURNING id
                """).bind("u", userId).mapValue(Long.class).one().block(TIMEOUT);
        database.sql("""
                INSERT INTO field_data_qa_items (field_data_id, persona_field_id, question_text, answer_text, source_type, embedding_model, embedding)
                VALUES (:fd, :f, '현장 질문', '현장 답변', 'REVIEW', 'BAAI/bge-m3', array_fill(0.01::real, ARRAY[1024])::vector)
                """).bind("fd", fieldDataId).bind("f", techId).then().block(TIMEOUT);

        List<SavePersonaSetRequest.Member> withFieldDataMembers = initialSet.personas().stream().map(m -> {
            long pid = Long.parseLong(m.personaId());
            if ("TECHNOLOGY".equals(m.field().code())) {
                var sameDraft = new PersonaDraft(m.name(), Long.parseLong(m.position().id()),
                        Long.parseLong(m.field().id()), null, List.of(techIds.get(0), techIds.get(1)), null,
                        Long.parseLong(m.gender().id()), Long.parseLong(m.affinity().id()));
                return new SavePersonaSetRequest.Member(pid, sameDraft, m.avatarId(),
                        new SavePersonaSetRequest.FieldDataSelection(fieldDataId));
            }
            return new SavePersonaSetRequest.Member(pid, null, m.avatarId());
        }).toList();
        var fdRev = personaService.saveSet(projectId, userId, new SavePersonaSetRequest(setId, withFieldDataMembers)).block(TIMEOUT);
        assertThat(fdRev.created()).isTrue();

        var fdClaims = dispatchRepository.claimDue(10, 3, Duration.ofSeconds(30), Duration.ofSeconds(30))
                .collectList().block(TIMEOUT);
        assertThat(fdClaims).anySatisfy(c -> {
            assertThat(c.body()).contains("인증·권한 설계, 데이터 이관 검증");
            assertThat(c.body()).contains("\"fieldDataId\": \"" + fieldDataId + "\"");
        });

        // 8. 다중 세부분야 + 현장데이터 조합의 준비 상태(questionReadiness / findPreparedPersona) 교차 검증
        database.sql("""
                UPDATE personas SET prompt = '현장 반영 프롬프트'
                WHERE project_id = :p AND field_data_id = :fd
                """).bind("p", projectId).bind("fd", fieldDataId).then().block(TIMEOUT);
        database.sql("""
                INSERT INTO questions (persona_id, question_text, priority)
                SELECT persona_id, '현장 질문', 1 FROM personas WHERE project_id = :p AND field_data_id = :fd
                """).bind("p", projectId).bind("fd", fieldDataId).then().block(TIMEOUT);

        var reorderedTechDraft = new PersonaDraft(techMember.name(), Long.parseLong(techMember.position().id()),
                techId, null, List.of(techIds.get(1), techIds.get(0)), null,
                Long.parseLong(techMember.gender().id()), Long.parseLong(techMember.affinity().id()));
        var subsetTechDraft = new PersonaDraft(techMember.name(), Long.parseLong(techMember.position().id()),
                techId, null, List.of(techIds.get(0)), null,
                Long.parseLong(techMember.gender().id()), Long.parseLong(techMember.affinity().id()));

        // 순서만 다른 {B, A} + 동일 현장데이터 -> true (재사용 가능)
        assertThat(personaService.questionReadiness(projectId, userId, reorderedTechDraft, fieldDataId).block(TIMEOUT)).isTrue();
        // 축소된 {A} + 동일 현장데이터 -> false (대표 specialty_id가 같아도 {A, B}를 오인 재사용하면 안 됨)
        assertThat(personaService.questionReadiness(projectId, userId, subsetTechDraft, fieldDataId).block(TIMEOUT)).isFalse();
        // 동일 {A, B} + 현장데이터 해제(null) -> true (최초 위원 재사용 가능)
        assertThat(personaService.questionReadiness(projectId, userId, reorderedTechDraft, null).block(TIMEOUT)).isTrue();
    }

    private long idOf(String sql) {
        return database.sql(sql).mapValue(Long.class).one().block(TIMEOUT);
    }

    private List<Long> specialtyIds(long projectId, long fieldId) {
        return database.sql("""
                SELECT project_persona_specialty_id FROM project_persona_specialties
                WHERE project_id = :p AND persona_field_id = :f AND is_active
                ORDER BY project_persona_specialty_id
                """).bind("p", projectId).bind("f", fieldId).mapValue(Long.class).all().collectList().block(TIMEOUT);
    }
}
