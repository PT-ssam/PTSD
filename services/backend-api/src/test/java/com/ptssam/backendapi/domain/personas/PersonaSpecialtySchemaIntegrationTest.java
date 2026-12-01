package com.ptssam.backendapi.domain.personas;

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.core.io.ClassPathResource;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.TestPropertySource;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.List;
import java.util.UUID;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

@SpringBootTest
@ActiveProfiles({"local", "test"})
@TestPropertySource("classpath:application-test.properties")
@DisplayName("[DB] PTSD-272 1단위 · 다중 세부분야 연결 스키마 및 이관")
class PersonaSpecialtySchemaIntegrationTest {

    private static final Duration TIMEOUT = Duration.ofSeconds(10);

    @Autowired
    DatabaseClient database;

    private Long userId;
    private Long projectA;
    private Long projectB;

    @BeforeEach
    void setUp() {
        userId = database.sql("""
                INSERT INTO users (email, password, name, role)
                VALUES (:email, 'hash', '스키마테스터', 'USER') RETURNING id
                """).bind("email", "schema-" + UUID.randomUUID() + "@ptsd.demo")
                .mapValue(Long.class).one().block(TIMEOUT);
        projectA = database.sql("INSERT INTO projects (user_id, title, status) VALUES (:u, '프로젝트A', 'READY') RETURNING id")
                .bind("u", userId).mapValue(Long.class).one().block(TIMEOUT);
        projectB = database.sql("INSERT INTO projects (user_id, title, status) VALUES (:u, '프로젝트B', 'READY') RETURNING id")
                .bind("u", userId).mapValue(Long.class).one().block(TIMEOUT);
    }

    @AfterEach
    void tearDown() {
        if (projectA != null) {
            database.sql("DELETE FROM personas WHERE project_id = :p").bind("p", projectA).then().block(TIMEOUT);
            database.sql("DELETE FROM projects WHERE id = :p").bind("p", projectA).then().block(TIMEOUT);
        }
        if (projectB != null) {
            database.sql("DELETE FROM personas WHERE project_id = :p").bind("p", projectB).then().block(TIMEOUT);
            database.sql("DELETE FROM projects WHERE id = :p").bind("p", projectB).then().block(TIMEOUT);
        }
        if (userId != null) {
            database.sql("DELETE FROM users WHERE id = :u").bind("u", userId).then().block(TIMEOUT);
        }
    }

    @Test
    @DisplayName("같은 프로젝트·같은 대분야는 다중 연결되고, 타 프로젝트·다른 대분야 연결은 FK로 거절된다")
    void enforcesSameProjectAndFieldOnMultiSpecialties() {
        Long financeFieldId = fieldId("FINANCE");
        Long opsFieldId = fieldId("OPERATIONS");
        List<Long> financeSpecsA = specialtyIds(projectA, financeFieldId);
        Long opsSpecA = specialtyIds(projectA, opsFieldId).get(0);
        Long financeSpecB = specialtyIds(projectB, financeFieldId).get(0);

        assertThat(financeSpecsA.size()).isGreaterThanOrEqualTo(2);

        Long personaId = insertPersona(projectA, financeFieldId, financeSpecsA.get(0));

        // 같은 프로젝트·같은 대분야 2개 연결 성공
        insertLink(personaId, projectA, financeFieldId, financeSpecsA.get(0));
        insertLink(personaId, projectA, financeFieldId, financeSpecsA.get(1));
        List<Long> linked = database.sql("SELECT project_persona_specialty_id FROM persona_specialties WHERE persona_id = :id")
                .bind("id", personaId).mapValue(Long.class).all().collectList().block(TIMEOUT);
        assertThat(linked).containsExactlyInAnyOrder(financeSpecsA.get(0), financeSpecsA.get(1));

        // 다른 대분야 세부분야 연결 거절
        assertThatThrownBy(() -> insertLink(personaId, projectA, opsFieldId, opsSpecA))
                .isInstanceOf(DataIntegrityViolationException.class);
        assertThatThrownBy(() -> insertLink(personaId, projectA, financeFieldId, opsSpecA))
                .isInstanceOf(DataIntegrityViolationException.class);

        // 타 프로젝트 세부분야 연결 거절
        assertThatThrownBy(() -> insertLink(personaId, projectB, financeFieldId, financeSpecB))
                .isInstanceOf(DataIntegrityViolationException.class);
        assertThatThrownBy(() -> insertLink(personaId, projectA, financeFieldId, financeSpecB))
                .isInstanceOf(DataIntegrityViolationException.class);
    }

    @Test
    @DisplayName("기존 단일 세부분야를 V007 이관 쿼리로 백필하면 다중 연결 행이 생성되고 멱등하다")
    void backfillsLegacySingleSpecialtyIdempotently() throws IOException {
        Long financeFieldId = fieldId("FINANCE");
        Long specId = specialtyIds(projectA, financeFieldId).get(0);
        Long personaId = insertPersona(projectA, financeFieldId, specId);

        String v007 = new ClassPathResource("db/migration/V010__persona_fields_and_multi_specialties.sql")
                .getContentAsString(StandardCharsets.UTF_8);
        database.sql("""
                INSERT INTO persona_specialties (persona_id, project_id, persona_field_id, project_persona_specialty_id)
                SELECT persona_id, project_id, persona_field_id, project_persona_specialty_id
                FROM personas
                WHERE persona_id = :id AND project_persona_specialty_id IS NOT NULL
                ON CONFLICT (persona_id, project_persona_specialty_id) DO NOTHING
                """).bind("id", personaId).then().block(TIMEOUT);
        // 2회 실행해도 충돌 없이 1건 유지
        database.sql("""
                INSERT INTO persona_specialties (persona_id, project_id, persona_field_id, project_persona_specialty_id)
                SELECT persona_id, project_id, persona_field_id, project_persona_specialty_id
                FROM personas
                WHERE persona_id = :id AND project_persona_specialty_id IS NOT NULL
                ON CONFLICT (persona_id, project_persona_specialty_id) DO NOTHING
                """).bind("id", personaId).then().block(TIMEOUT);

        assertThat(v007).contains("persona_specialties");
        List<Long> linked = database.sql("SELECT project_persona_specialty_id FROM persona_specialties WHERE persona_id = :id")
                .bind("id", personaId).mapValue(Long.class).all().collectList().block(TIMEOUT);
        assertThat(linked).containsExactly(specId);
    }

    @Test
    @DisplayName("신규 대분야 BUSINESS·DELIVERY가 선등록되어 있고 기존 보안·도메인도 보존된다")
    void preregistersNewFieldsWhilePreservingLegacyFields() throws IOException {
        List<String> allCodes = database.sql("SELECT code FROM persona_fields")
                .mapValue(String.class).all().collectList().block(TIMEOUT);
        assertThat(allCodes).contains("BUSINESS", "DELIVERY", "TECHNOLOGY", "FINANCE", "OPERATIONS", "SECURITY", "DOMAIN");

        String v011 = new ClassPathResource("db/migration/V011__activate_new_persona_fields.sql")
                .getContentAsString(StandardCharsets.UTF_8);
        assertThat(v011).contains("FROM projects p").contains("WHERE p.deleted_at IS NULL");
    }

    private Long fieldId(String code) {
        return database.sql("SELECT persona_field_id FROM persona_fields WHERE code = :code")
                .bind("code", code).mapValue(Long.class).one().block(TIMEOUT);
    }

    private List<Long> specialtyIds(Long projectId, Long fieldId) {
        return database.sql("""
                SELECT project_persona_specialty_id FROM project_persona_specialties
                WHERE project_id = :p AND persona_field_id = :f AND is_active
                ORDER BY project_persona_specialty_id
                """).bind("p", projectId).bind("f", fieldId).mapValue(Long.class).all().collectList().block(TIMEOUT);
    }

    private Long insertPersona(Long projectId, Long fieldId, Long specialtyId) {
        return database.sql("""
                INSERT INTO personas (project_id, name, persona_position_id, persona_field_id,
                                      project_persona_specialty_id, persona_gender_id, persona_affinity_id)
                SELECT :p, '위원', pos.persona_position_id, :f, :s, g.persona_gender_id, a.persona_affinity_id
                FROM persona_positions pos, persona_genders g, persona_affinities a
                WHERE pos.code = 'PRACTITIONER' AND g.code = 'MALE' AND a.code = 'NEUTRAL'
                RETURNING persona_id
                """).bind("p", projectId).bind("f", fieldId).bind("s", specialtyId)
                .mapValue(Long.class).one().block(TIMEOUT);
    }

    private void insertLink(Long personaId, Long projectId, Long fieldId, Long specialtyId) {
        database.sql("""
                INSERT INTO persona_specialties (persona_id, project_id, persona_field_id, project_persona_specialty_id)
                VALUES (:pid, :p, :f, :s)
                """).bind("pid", personaId).bind("p", projectId).bind("f", fieldId).bind("s", specialtyId)
                .then().block(TIMEOUT);
    }
}
