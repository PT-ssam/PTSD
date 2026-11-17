package com.ptssam.backendapi.domain.user;

import com.ptssam.backendapi.domain.user.entity.User;
import com.ptssam.backendapi.domain.user.repository.UserRepository;
import com.ptssam.backendapi.global.security.JwtService;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Disabled;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Nested;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.MethodSource;
import org.junit.jupiter.api.Named;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.http.HttpMethod;
import org.springframework.http.MediaType;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.TestPropertySource;
import org.springframework.test.web.reactive.server.WebTestClient;
import tools.jackson.databind.ObjectMapper;

import java.time.Duration;
import java.time.OffsetDateTime;
import java.util.HashMap;
import java.util.Map;
import java.util.UUID;

import java.util.stream.Stream;

import static org.assertj.core.api.Assertions.assertThat;

@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT)
@ActiveProfiles({"local", "test"})
@TestPropertySource("classpath:application-test.properties")
@DisplayName("[API] 회원 · 내 정보·가입 소속")
class UserProfileHttpIntegrationTest {

    private static final String PROFILE = "/api/user/me";
    private static final Duration TIMEOUT = Duration.ofSeconds(10);

    @LocalServerPort int port;
    @Autowired JwtService jwt;
    @Autowired UserRepository users;
    @Autowired DatabaseClient database;
    @Autowired ObjectMapper mapper;

    private WebTestClient client;
    private User member;
    private User otherMember;
    private Long companyId;
    private Long departmentId;
    private String companyName;
    private Long signedUpUserId;
    private String accessToken;

    @BeforeEach
    void setUp() {
        client = WebTestClient.bindToServer().baseUrl("http://localhost:" + port)
                .responseTimeout(TIMEOUT).build();
        member = createMember("기존 이름");
        accessToken = jwt.createAccessToken(member.getId(), 0);
    }

    @AfterEach
    void cleanUp() {
        if (member != null) users.deleteById(member.getId()).block(TIMEOUT);
        if (otherMember != null) users.deleteById(otherMember.getId()).block(TIMEOUT);
        if (signedUpUserId != null) users.deleteById(signedUpUserId).block(TIMEOUT);
        if (companyId != null) {
            deleteCompany(companyId);
        }
    }

    private void deleteCompany(long id) {
        database.sql("DELETE FROM job_positions WHERE department_id IN (SELECT id FROM departments WHERE company_id = :id)")
                .bind("id", id).then().block(TIMEOUT);
        database.sql("DELETE FROM departments WHERE company_id = :id").bind("id", id).then().block(TIMEOUT);
        database.sql("DELETE FROM companies WHERE id = :id").bind("id", id).then().block(TIMEOUT);
    }

    static Stream<Named<String>> invalidNameCases() {
        return Stream.of(
                Named.of("이름 누락", "{}"),
                Named.of("이름 null", "{\"name\":null}"),
                Named.of("공백 이름", "{\"name\":\"  \"}"),
                Named.of("최대 길이 초과", "{\"name\":\"123456789012345678901\"}"));
    }

    @Nested
    @DisplayName("GET /api/user/me · 내 정보 조회")
    class ProfileRead {

        @DisplayName("본인 정보 조회 → 공개 필드만 반환")
        @Test
        void returnsOnlyOwnProfileFields() {
            long jobPositionId = createPosition();
            database.sql("UPDATE users SET job_position_id = :position WHERE id = :id")
                    .bind("position", jobPositionId).bind("id", member.getId()).then().block(TIMEOUT);
            database.sql("UPDATE users SET role = 'ADMIN' WHERE id = :id")
                    .bind("id", member.getId()).then().block(TIMEOUT);

            client.get().uri(PROFILE).headers(headers -> headers.setBearerAuth(accessToken))
                    .exchange().expectStatus().isOk().expectBody()
                    .jsonPath("$.data.length()").isEqualTo(7)
                    .jsonPath("$.data.userId").isEqualTo(member.getId())
                    .jsonPath("$.data.email").isEqualTo(member.getEmail())
                    .jsonPath("$.data.name").isEqualTo(member.getName())
                    .jsonPath("$.data.role").isEqualTo("ADMIN")
                    .jsonPath("$.data.company").isEqualTo(companyName)
                    .jsonPath("$.data.department").isEqualTo("개발팀")
                    .jsonPath("$.data.position").isEqualTo("대리");
        }

        @DisplayName("소속 미지정 회원 조회 → 회사·부서·직책은 null")
        @Test
        void returnsExplicitNullForAnUnsetAffiliation() {
            String token = signUp(Map.of());
            client.get().uri(PROFILE).headers(headers -> headers.setBearerAuth(token))
                    .exchange().expectStatus().isOk().expectBody()
                    .jsonPath("$.data.company").hasJsonPath()
                    .jsonPath("$.data.company").isEqualTo(null)
                    .jsonPath("$.data.department").hasJsonPath()
                    .jsonPath("$.data.department").isEqualTo(null)
                    .jsonPath("$.data.position").hasJsonPath()
                    .jsonPath("$.data.position").isEqualTo(null);
            assertThat(users.findById(signedUpUserId).block(TIMEOUT).getJobPositionId()).isNull();
        }
    }

    @Nested
    @DisplayName("POST /api/user/signup · 가입 소속")
    class SignupAffiliation {

        @DisplayName("소속 입력이 비활성인 가입 → 전달한 소속 ID 무시")
        @Test
        void signsUpWithoutUsingSubmittedAffiliationIds() {
            String token = signUp(Map.of("departmentId", -1L, "jobPositionId", Long.MAX_VALUE));

            client.get().uri(PROFILE).headers(headers -> headers.setBearerAuth(token))
                    .exchange().expectStatus().isOk().expectBody()
                    .jsonPath("$.data.company").isEqualTo(null)
                    .jsonPath("$.data.department").isEqualTo(null)
                    .jsonPath("$.data.position").isEqualTo(null);
            assertThat(users.findById(signedUpUserId).block(TIMEOUT).getJobPositionId()).isNull();
        }

        @DisplayName("회사만 지정 → 회사 소속으로 가입")
        @Test
        @Disabled("가입 소속 입력 활성화 시 복원")
        void signsUpWithOnlyACompany() {
            createCompany();
            String token = signUp(Map.of("companyId", companyId));

            client.get().uri(PROFILE).headers(headers -> headers.setBearerAuth(token))
                    .exchange().expectStatus().isOk().expectBody()
                    .jsonPath("$.data.company").isEqualTo(companyName)
                    .jsonPath("$.data.department").hasJsonPath()
                    .jsonPath("$.data.department").isEqualTo(null)
                    .jsonPath("$.data.position").hasJsonPath()
                    .jsonPath("$.data.position").isEqualTo(null);
            assertThat(users.findById(signedUpUserId).block(TIMEOUT).getJobPositionId()).isNotNull();
        }

        @DisplayName("회사·부서 지정 → 부서 소속으로 가입")
        @Test
        @Disabled("가입 소속 입력 활성화 시 복원")
        void signsUpWithCompanyAndDepartment() {
            createCompany();
            departmentId = createDepartment("개발팀");
            String token = signUp(Map.of("companyId", companyId, "departmentId", departmentId));

            client.get().uri(PROFILE).headers(headers -> headers.setBearerAuth(token))
                    .exchange().expectStatus().isOk().expectBody()
                    .jsonPath("$.data.company").isEqualTo(companyName)
                    .jsonPath("$.data.department").isEqualTo("개발팀")
                    .jsonPath("$.data.position").hasJsonPath()
                    .jsonPath("$.data.position").isEqualTo(null);
            assertThat(users.findById(signedUpUserId).block(TIMEOUT).getJobPositionId()).isNotNull();
        }

        @DisplayName("회사·부서·직책 지정 → 직책 소속으로 가입")
        @Test
        @Disabled("가입 소속 입력 활성화 시 복원")
        void signsUpWithCompanyDepartmentAndJobPosition() {
            long jobPositionId = createPosition();
            String token = signUp(Map.of(
                    "companyId", companyId, "departmentId", departmentId, "jobPositionId", jobPositionId));

            client.get().uri(PROFILE).headers(headers -> headers.setBearerAuth(token))
                    .exchange().expectStatus().isOk().expectBody()
                    .jsonPath("$.data.company").isEqualTo(companyName)
                    .jsonPath("$.data.department").isEqualTo("개발팀")
                    .jsonPath("$.data.position").isEqualTo("대리");
            assertThat(users.findById(signedUpUserId).block(TIMEOUT).getJobPositionId()).isEqualTo(jobPositionId);
        }

        @DisplayName("소속 입력 조합 오류 → 가입 거절")
        @Test
        @Disabled("가입 소속 입력 활성화 시 복원")
        void rejectsInvalidAffiliationSelections() {
            long positionId = createPosition();
            signUpRequest(Map.of("companyId", companyId, "jobPositionId", positionId)).expectStatus().isBadRequest();
            signUpRequest(Map.of("departmentId", departmentId)).expectStatus().isBadRequest();
            signUpRequest(Map.of("jobPositionId", positionId)).expectStatus().isBadRequest();
            signUpRequest(Map.of("departmentId", departmentId, "jobPositionId", positionId)).expectStatus().isBadRequest();
            signUpRequest(Map.of("companyId", Long.MAX_VALUE)).expectStatus().isBadRequest();
        }

        @DisplayName("회사·부서·직책 계층 불일치 → 가입 거절")
        @Test
        @Disabled("가입 소속 입력 활성화 시 복원")
        void rejectsDepartmentAndPositionOutsideTheSelectedHierarchy() {
            long positionId = createPosition();
            long otherDepartmentId = createDepartment("다른 부서");
            long placeholderPositionId = database.sql("""
                    SELECT id FROM job_positions WHERE department_id = :id AND name IS NULL
                    """).bind("id", departmentId).mapValue(Long.class).one().block(TIMEOUT);
            long placeholderDepartmentId = database.sql("""
                    SELECT id FROM departments WHERE company_id = :id AND name IS NULL
                    """).bind("id", companyId).mapValue(Long.class).one().block(TIMEOUT);
            long otherCompanyId = insertCompany("다른 회사 " + UUID.randomUUID());
            try {
                signUpRequest(Map.of("companyId", otherCompanyId, "departmentId", departmentId))
                        .expectStatus().isBadRequest();
                signUpRequest(Map.of("companyId", companyId, "departmentId", otherDepartmentId, "jobPositionId", positionId))
                        .expectStatus().isBadRequest();
                signUpRequest(Map.of("companyId", companyId, "departmentId", departmentId, "jobPositionId", placeholderPositionId))
                        .expectStatus().isBadRequest();
                signUpRequest(Map.of("companyId", companyId, "departmentId", placeholderDepartmentId))
                        .expectStatus().isBadRequest();
            } finally {
                deleteCompany(otherCompanyId);
            }
        }
    }

    @Nested
    @DisplayName("PATCH /api/user/me · 내 정보 수정")
    class ProfileUpdate {

        @DisplayName("본인 정보 수정 → 이름·수정 시각만 변경")
        @Test
        void updatesOnlyNameAndTimestampForTheAuthenticatedAccount() {
            otherMember = createMember("다른 회원");
            long jobPositionId = createPosition();
            OffsetDateTime previousUpdate = OffsetDateTime.parse("2000-01-01T00:00:00Z");
            database.sql("UPDATE users SET updated_at = :updatedAt, job_position_id = :position WHERE id = :id")
                    .bind("updatedAt", previousUpdate).bind("position", jobPositionId)
                    .bind("id", member.getId()).then().block(TIMEOUT);

            csrfRequest(HttpMethod.PATCH, PROFILE, accessToken).bodyValue(Map.of(
                            "userId", otherMember.getId(), "name", " 새 이름 ", "role", "ADMIN",
                            "email", "other@example.invalid", "password", "new-password", "companyId", 999,
                            "jobPositionId", 999, "deletedAt", "2026-11-12T00:00:00Z"))
                    .exchange().expectStatus().isOk().expectBody()
                    .jsonPath("$.data.length()").isEqualTo(7)
                    .jsonPath("$.data.userId").isEqualTo(member.getId())
                    .jsonPath("$.data.email").isEqualTo(member.getEmail())
                    .jsonPath("$.data.name").isEqualTo(" 새 이름 ")
                    .jsonPath("$.data.role").isEqualTo("USER")
                    .jsonPath("$.data.company").isEqualTo(companyName)
                    .jsonPath("$.data.department").isEqualTo("개발팀")
                    .jsonPath("$.data.position").isEqualTo("대리");

            var saved = users.findById(member.getId()).block(TIMEOUT);
            assertThat(saved.getName()).isEqualTo(" 새 이름 ");
            assertThat(saved.getEmail()).isEqualTo(member.getEmail());
            assertThat(saved.getJobPositionId()).isEqualTo(jobPositionId);
            assertThat(saved.getPassword()).isEqualTo(member.getPassword());
            assertThat(saved.getDeletedAt()).isNull();
            assertThat(saved.getUpdatedAt()).isAfter(previousUpdate);
            assertThat(users.findById(otherMember.getId()).block(TIMEOUT).getName()).isEqualTo(otherMember.getName());
        }

        @DisplayName("이름 입력 오류 → 400·기존 이름 유지")
        @ParameterizedTest(name = "{index}. {0}")
        @MethodSource("com.ptssam.backendapi.domain.user.UserProfileHttpIntegrationTest#invalidNameCases")
        void rejectsInvalidNames(String body) {
            csrfRequest(HttpMethod.PATCH, PROFILE, accessToken).bodyValue(body).exchange().expectStatus().isBadRequest();
            assertThat(users.findById(member.getId()).block(TIMEOUT).getName()).isEqualTo(member.getName());
        }
    }

    @Nested
    @DisplayName("내 정보 조회·수정 · 인증·CSRF")
    class ProfileSecurity {

        @DisplayName("인증 또는 수정 요청의 CSRF 누락 → 접근 거절")
        @Test
        void requiresAuthenticationAndCsrfForTheUpdate() {
            client.get().uri(PROFILE).exchange().expectStatus().isUnauthorized();
            csrfRequest(HttpMethod.PATCH, PROFILE, null).bodyValue(Map.of("name", "새 이름"))
                    .exchange().expectStatus().isUnauthorized();
            client.patch().uri(PROFILE).headers(headers -> headers.setBearerAuth(accessToken))
                    .contentType(MediaType.APPLICATION_JSON).bodyValue(Map.of("name", "새 이름"))
                    .exchange().expectStatus().isForbidden();
        }
    }

    private User createMember(String name) {
        return users.save(User.builder().email(UUID.randomUUID() + "@example.invalid").name(name)
                .password("fixture-only").build()).block(TIMEOUT);
    }

    private void createCompany() {
        companyName = "테스트 회사 " + UUID.randomUUID();
        companyId = insertCompany(companyName);
    }

    private long insertCompany(String name) {
        return database.sql("INSERT INTO companies (name) VALUES (:name) RETURNING id")
                .bind("name", name).mapValue(Long.class).one().block(TIMEOUT);
    }

    private long createDepartment(String name) {
        return database.sql("INSERT INTO departments (company_id, name) VALUES (:id, :name) RETURNING id")
                .bind("id", companyId).bind("name", name).mapValue(Long.class).one().block(TIMEOUT);
    }

    private long createPosition() {
        createCompany();
        departmentId = createDepartment("개발팀");
        return database.sql("INSERT INTO job_positions (department_id, name) VALUES (:id, '대리') RETURNING id")
                .bind("id", departmentId).mapValue(Long.class).one().block(TIMEOUT);
    }

    private String signUp(Map<String, Long> selection) {
        var response = signUpRequest(selection).expectStatus().isCreated().expectBody().returnResult();
        signedUpUserId = mapper.readTree(response.getResponseBody()).path("data").path("userId").asLong();
        return jwt.createAccessToken(signedUpUserId, 0);
    }

    private WebTestClient.ResponseSpec signUpRequest(Map<String, Long> selection) {
        Map<String, Object> request = new HashMap<>(selection);
        request.put("email", UUID.randomUUID() + "@example.invalid");
        request.put("password", "Test1234!");
        request.put("name", "가입 회원");
        return csrfRequest(HttpMethod.POST, "/api/user/signup", null).bodyValue(request).exchange();
    }

    private WebTestClient.RequestBodySpec csrfRequest(HttpMethod method, String path, String bearerToken) {
        var csrf = client.get().uri("/api/user/csrf").exchange()
                .expectStatus().isOk().expectBody().returnResult();
        var data = mapper.readTree(csrf.getResponseBody()).path("data");
        var request = client.method(method).uri(path)
                .contentType(MediaType.APPLICATION_JSON)
                .cookie("XSRF-TOKEN", csrf.getResponseCookies().getFirst("XSRF-TOKEN").getValue())
                .header(data.path("headerName").asString(), data.path("token").asString());
        if (bearerToken != null) request.headers(headers -> headers.setBearerAuth(bearerToken));
        return request;
    }
}
