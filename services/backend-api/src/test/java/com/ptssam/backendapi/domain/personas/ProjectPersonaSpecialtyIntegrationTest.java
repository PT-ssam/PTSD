package com.ptssam.backendapi.domain.personas;

import com.ptssam.backendapi.global.security.JwtService;
import com.ptssam.backendapi.support.TestHttp;
import io.r2dbc.spi.ConnectionFactory;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.TestInstance;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.core.io.ClassPathResource;
import org.springframework.r2dbc.connection.init.ResourceDatabasePopulator;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.context.TestPropertySource;
import org.springframework.test.web.reactive.server.WebTestClient;

import java.time.Duration;
import java.util.UUID;

import static org.assertj.core.api.Assertions.assertThat;

@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT)
@ActiveProfiles({"local", "test"})
@TestPropertySource(locations = "classpath:application-test.properties", properties = {
        "spring.sql.init.mode=never", "aws.s3.enabled=false", "app.dev-seed.enabled=false",
        "app.document-jobs.dispatch.enabled=false", "app.persona-jobs.dispatch.enabled=false",
        "app.file-parsing.dispatch.enabled=false"
})
@TestInstance(TestInstance.Lifecycle.PER_CLASS)
@DisplayName("[API] 프로젝트 세부 분야 조회")
class ProjectPersonaSpecialtyIntegrationTest {
    private static final String SCHEMA = "persona_specialties_" + UUID.randomUUID().toString().replace("-", "");
    private static final long LARGE_SPECIALTY_ID = 9_007_199_254_740_993L;
    private static final Duration WAIT = Duration.ofSeconds(10);
    private static final String PATH = "/api/project/{projectId}/persona-specialties";

    @Autowired DatabaseClient db;
    @Autowired ConnectionFactory factory;
    @Autowired JwtService jwt;
    @LocalServerPort int port;

    private WebTestClient http;
    private boolean schemaCreated;
    private String token;
    private long ownProject;
    private long otherProject;
    private long emptyProject;
    private long inactiveFieldProject;
    private long deletedProject;
    private long firstSpecialty;
    private long secondSpecialty;

    @DynamicPropertySource
    static void isolateConnections(DynamicPropertyRegistry registry) {
        registry.add("spring.r2dbc.properties.schema", () -> SCHEMA);
    }

    @BeforeAll
    void prepare() {
        assertThat(db.sql("SELECT current_database()").mapValue(String.class).one().block(WAIT)).isEqualTo("ptssam_test");
        db.sql("CREATE SCHEMA " + SCHEMA).then().block(WAIT);
        schemaCreated = true;
        new ResourceDatabasePopulator(new ClassPathResource("schema.sql"),
                new ClassPathResource("db/local/session-seed.sql")).populate(factory).block(WAIT);
        http = TestHttp.client(port, WAIT);
        ownProject = id("SELECT min(id) FROM projects");
        otherProject = id("SELECT max(id) FROM projects");
        long owner = id("SELECT min(user_id) FROM projects");
        token = jwt.createAccessToken(owner, 0);
        emptyProject = id("INSERT INTO projects(user_id,title) VALUES (" + owner + ",'빈 제안') RETURNING id");
        inactiveFieldProject = id("INSERT INTO projects(user_id,title) VALUES ("
                + owner + ",'비활성 분야만 있는 제안') RETURNING id");
        deletedProject = id("INSERT INTO projects(user_id,title,deleted_at) VALUES ("
                + owner + ",'삭제된 제안',now()) RETURNING id");

        db.sql("DELETE FROM project_persona_specialties WHERE project_id IN (:own,:empty,:inactiveField)")
                .bind("own", ownProject).bind("empty", emptyProject).bind("inactiveField", inactiveFieldProject)
                .then().block(WAIT);
        firstSpecialty = specialty(ownProject, "FINANCE", "사업비", true);
        secondSpecialty = specialty(ownProject, "FINANCE", "예산", true);
        long thirdSpecialty = specialty(ownProject, "TECHNOLOGY", "아키텍처", true);
        db.sql("UPDATE project_persona_specialties SET project_persona_specialty_id=:large "
                        + "WHERE project_persona_specialty_id=:id")
                .bind("large", LARGE_SPECIALTY_ID).bind("id", thirdSpecialty).then().block(WAIT);
        specialty(ownProject, "TECHNOLOGY", "비활성 세부 분야", false);
        specialty(ownProject, "SECURITY", "비활성 분야의 선택지", true);
        specialty(emptyProject, "FINANCE", "선택 불가", false);
        specialty(inactiveFieldProject, "SECURITY", "비활성 분야의 유일한 선택지", true);
        db.sql("UPDATE persona_fields SET is_active=false WHERE code='SECURITY'").then().block(WAIT);
    }

    @AfterAll
    void removeSchema() {
        if (schemaCreated) db.sql("DROP SCHEMA " + SCHEMA + " CASCADE").then().block(WAIT);
    }

    @Test
    @DisplayName("소유 프로젝트의 활성 선택지만 분야별로 묶고 ID를 문자열로 반환")
    void activeSpecialties() {
        get(ownProject).expectStatus().isOk().expectBody()
                .jsonPath("$.status").isEqualTo(200)
                .jsonPath("$.data.length()").isEqualTo(2)
                .jsonPath("$.data[0].fieldCode").isEqualTo("FINANCE")
                .jsonPath("$.data[0].specialties.length()").isEqualTo(2)
                .jsonPath("$.data[0].specialties[0].specialtyId")
                .value(value -> assertThat(value).isEqualTo(Long.toString(firstSpecialty)))
                .jsonPath("$.data[0].specialties[0].name").isEqualTo("사업비")
                .jsonPath("$.data[0].specialties[1].specialtyId")
                .value(value -> assertThat(value).isEqualTo(Long.toString(secondSpecialty)))
                .jsonPath("$.data[1].fieldCode").isEqualTo("TECHNOLOGY")
                .jsonPath("$.data[1].specialties.length()").isEqualTo(1)
                .jsonPath("$.data[1].specialties[0].specialtyId")
                .value(value -> assertThat(value).isEqualTo("9007199254740993"));
    }

    @Test
    @DisplayName("선택 가능한 세부 분야가 없으면 200과 빈 배열 반환")
    void noActiveSpecialties() {
        get(emptyProject).expectStatus().isOk().expectBody().jsonPath("$.data").isArray()
                .jsonPath("$.data.length()").isEqualTo(0);
    }

    @Test
    @DisplayName("활성 세부 분야가 비활성 분야에만 속하면 200과 빈 배열 반환")
    void specialtiesOnlyInInactiveField() {
        get(inactiveFieldProject).expectStatus().isOk().expectBody().jsonPath("$.data").isArray()
                .jsonPath("$.data.length()").isEqualTo(0);
    }

    @Test
    @DisplayName("타인 소유·소프트 삭제·존재하지 않는 프로젝트는 각각 404")
    void inaccessibleProjects() {
        get(otherProject).expectStatus().isNotFound();
        get(deletedProject).expectStatus().isNotFound();
        get(Long.MAX_VALUE).expectStatus().isNotFound();
    }

    @Test
    @DisplayName("토큰 없이 요청하면 401")
    void authenticationRequired() {
        http.get().uri(PATH, ownProject).exchange().expectStatus().isUnauthorized();
    }

    private WebTestClient.ResponseSpec get(long project) {
        return http.get().uri(PATH, project).headers(headers -> headers.setBearerAuth(token)).exchange();
    }

    private long specialty(long project, String field, String name, boolean active) {
        return db.sql("""
                INSERT INTO project_persona_specialties(project_id, persona_field_id, name, is_active)
                SELECT :project, persona_field_id, :name, :active FROM persona_fields WHERE code=:field
                RETURNING project_persona_specialty_id
                """).bind("project", project).bind("field", field).bind("name", name).bind("active", active)
                .mapValue(Long.class).one().block(WAIT);
    }

    private long id(String sql) {
        return db.sql(sql).mapValue(Long.class).one().block(WAIT);
    }
}
