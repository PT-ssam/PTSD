package com.ptssam.backendapi.domain.projects;

import com.ptssam.backendapi.domain.projects.entity.ProjectFileType;
import com.ptssam.backendapi.domain.projects.entity.ProjectStatus;
import com.ptssam.backendapi.domain.projects.service.ProjectService;
import com.ptssam.backendapi.domain.projects.repository.DocumentJobRepository;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Named;
import org.junit.jupiter.api.Nested;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.MethodSource;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.TestPropertySource;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Mono;
import tools.jackson.databind.ObjectMapper;

import java.time.Duration;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.stream.Stream;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

@SpringBootTest
@ActiveProfiles({"local", "test"})
@TestPropertySource("classpath:application-test.properties")
@DisplayName("[서비스] 프로젝트 · 등록 완료")
class ProjectCompletionTest {

    private static final Duration TIMEOUT = Duration.ofSeconds(10);

    @Autowired DocumentJobRepository jobs;
    @Autowired ProjectService service;
    @Autowired DatabaseClient database;
    @Autowired ObjectMapper mapper;

    private long userId;

    @BeforeEach
    void prepareTestData() {
        // 선점 쿼리는 프로젝트 구분 없이 큐 전체를 읽으므로 테스트마다 빈 작업 큐에서 시작한다.
        database.sql("DELETE FROM project_document_jobs").then().block(TIMEOUT);
        userId = database.sql("""
                INSERT INTO users (email, password, name)
                VALUES (:email, 'unused', 'Project owner')
                RETURNING id
                """)
                .bind("email", UUID.randomUUID() + "@example.invalid")
                .mapValue(Long.class).one().block(TIMEOUT);
    }

    @Nested
    @DisplayName("등록 완료 · 작업 저장·멱등성·롤백")
    class CompletionPersistence {

        @ParameterizedTest(name = "{0}")
        @MethodSource("com.ptssam.backendapi.domain.projects.ProjectCompletionTest#completionOrders")
        @DisplayName("제출 확정과 마지막 임베딩 순서에 관계없이 두 선점자 중 하나만 작업을 받는다")
        void claimsOnceWhenBothReady(boolean completeFirst) {
            long project = createProject(ProjectStatus.UPLOADING);
            uploadRequiredFiles(project);
            database.sql("""
                    INSERT INTO project_file_parsing_jobs(file_id, status)
                    SELECT id, 'SUCCEEDED' FROM project_files WHERE project_id = :id
                    """).bind("id", project).then().block(TIMEOUT);
            if (completeFirst) service.completeUploads(userId, project).block(TIMEOUT);
            for (String type : List.of("RFP", "PROPOSAL")) {
                assertThat(claimDrafts(project).block(TIMEOUT)).isEmpty();
                database.sql("""
                        INSERT INTO project_file_embedding_jobs(file_id, status)
                        SELECT id, 'SUCCEEDED' FROM project_files
                        WHERE project_id = :id AND file_type::text = :type
                        """).bind("id", project).bind("type", type).then().block(TIMEOUT);
            }
            if (!completeFirst) assertThat(claimDrafts(project).block(TIMEOUT)).isEmpty();
            service.completeUploads(userId, project).block(TIMEOUT);
            var claims = Mono.zip(claimDrafts(project), claimDrafts(project)).block(TIMEOUT);
            assertThat(Stream.concat(claims.getT1().stream(), claims.getT2().stream()).toList())
                    .containsExactly(findJob(project).id());
        }

        @ParameterizedTest(name = "{0}")
        @MethodSource("com.ptssam.backendapi.domain.projects.ProjectCompletionTest#claimOrders")
        @DisplayName("구·신 작업이 함께 대기하면 각 선점자는 자기 형식의 작업만 가져간다")
        void claimsOnlyMatchingSnapshot(boolean legacyFirst) {
            long legacyProject = createProject(ProjectStatus.PROCESSING, "기존 문서 분석 프로젝트");
            UUID legacy = database.sql("""
                    INSERT INTO project_document_jobs(project_id, files)
                    VALUES (:id, '[{"fileType":"RFP","storageKey":"old/rfp.pdf"},
                                   {"fileType":"PROPOSAL","storageKey":"old/proposal.pdf"}]'::jsonb)
                    RETURNING job_id
                    """).bind("id", legacyProject).mapValue(UUID.class).one().block(TIMEOUT);

            long project = createProject(ProjectStatus.UPLOADING, "최초 위원 초안 프로젝트");
            uploadRequiredFiles(project);
            service.completeUploads(userId, project).block(TIMEOUT);
            UUID draft = findJob(project).id();
            database.sql("""
                    WITH parsed AS (
                        INSERT INTO project_file_parsing_jobs(file_id, status)
                        SELECT id, 'SUCCEEDED' FROM project_files WHERE project_id = :id
                        RETURNING file_id
                    )
                    INSERT INTO project_file_embedding_jobs(file_id, status)
                    SELECT file_id, 'SUCCEEDED' FROM parsed
                    """).bind("id", project).then().block(TIMEOUT);

            var lease = Duration.ofMinutes(1);
            var grace = Duration.ofMinutes(2);
            var legacyClaims = jobs.claimDispatches(50, 4, lease, grace);
            var draftClaims = jobs.claimInitialDrafts(50, 4, lease, grace, false);
            var first = legacyFirst ? legacyClaims : draftClaims;
            var second = legacyFirst ? draftClaims : legacyClaims;
            UUID firstId = legacyFirst ? legacy : draft;
            UUID secondId = legacyFirst ? draft : legacy;

            // 두 작업 모두 선택 가능할 때 먼저 실행한 선점자가 상대 작업까지 가져가는지 검사한다.
            for (var step : List.of(Map.entry(first, firstId), Map.entry(second, secondId))) {
                assertThat(step.getKey().map(job -> job.claim().jobId())
                        .collectList().block(TIMEOUT))
                        .containsExactly(step.getValue());
            }
            assertThat(database.sql("""
                    SELECT dispatch_attempts FROM project_document_jobs WHERE job_id IN (:legacy, :draft)
                    """).bind("legacy", legacy).bind("draft", draft)
                    .mapValue(Integer.class).all().collectList().block(TIMEOUT)).containsExactly(1, 1);
        }

        @Test
        @DisplayName("동시 등록 완료 요청은 필수 파일을 담은 작업 하나를 저장한다")
        void concurrentCompletionsSaveOneJobWithRequiredFiles() {
            long projectId = createProject(ProjectStatus.UPLOADING);
            uploadRequiredFiles(projectId);
            upload(projectId, ProjectFileType.EXPECTED_QA);
            upload(projectId, ProjectFileType.ADDITIONAL);

            var results = Mono.zip(service.completeUploads(userId, projectId),
                    service.completeUploads(userId, projectId)).block(TIMEOUT);

            assertThat(results.getT1()).isEqualTo(ProjectStatus.PROCESSING);
            assertThat(results.getT2()).isEqualTo(ProjectStatus.PROCESSING);
            assertThat(projectStatus(projectId)).isEqualTo("PROCESSING");

            var job = findJob(projectId);
            assertThat(job.status()).isEqualTo("PENDING");
            assertThat(mapper.readTree(job.files())).isEqualTo(mapper.valueToTree(List.of(
                    file(projectId, ProjectFileType.RFP),
                    file(projectId, ProjectFileType.PROPOSAL),
                    file(projectId, ProjectFileType.EXPECTED_QA),
                    file(projectId, ProjectFileType.ADDITIONAL))));
            assertThat(service.completeUploads(userId, projectId).block(TIMEOUT))
                    .isEqualTo(ProjectStatus.PROCESSING);
            assertThat(findJob(projectId)).isEqualTo(job);
        }

        @Test
        @DisplayName("처리 중인 기존 프로젝트에 누락된 작업을 생성한다")
        void replaysLegacyProcessingProjectAndCreatesMissingJob() {
            long projectId = createProject(ProjectStatus.PROCESSING);
            uploadRequiredFiles(projectId);

            assertThat(findJob(projectId)).isNull();
            assertThat(service.completeUploads(userId, projectId).block(TIMEOUT))
                    .isEqualTo(ProjectStatus.PROCESSING);
            assertThat(findJob(projectId).status()).isEqualTo("PENDING");
        }

        @Test
        @DisplayName("작업 저장 실패 시 프로젝트 상태 변경을 롤백한다")
        void rollsBackProjectStatusWhenJobInsertFails() {
            long projectId = createProject(ProjectStatus.UPLOADING);
            uploadRequiredFiles(projectId);
            // 이 프로젝트에 대한 INSERT만 실패시켜 실제 DB 트랜잭션의 롤백을 확인한다.
            database.sql("""
                    ALTER TABLE project_document_jobs
                    ADD CONSTRAINT reject_test_project CHECK (project_id <> %d)
                    """.formatted(projectId)).then().block(TIMEOUT);
            try {
                assertThatThrownBy(() -> service.completeUploads(userId, projectId).block(TIMEOUT))
                        .isInstanceOf(org.springframework.dao.DataIntegrityViolationException.class);
                assertThat(projectStatus(projectId)).isEqualTo("UPLOADING");
                assertThat(findJob(projectId)).isNull();
            } finally {
                database.sql("ALTER TABLE project_document_jobs DROP CONSTRAINT reject_test_project")
                        .then().block(TIMEOUT);
            }
        }

        @ParameterizedTest(name = "{index}. 추가자료 {0}개")
        @ValueSource(ints = {0, 1, 5, 6})
        @DisplayName("추가자료 0·1·복수 개 모두 등록 완료하고 전체 파일을 스냅샷에 저장한다")
        void completesWithOptionalAdditionalFiles(int additionalCount) {
            long projectId = createProject(ProjectStatus.UPLOADING);
            uploadRequiredFiles(projectId);
            var expected = new java.util.ArrayList<Map<String, String>>();
            expected.add(file(projectId, ProjectFileType.RFP));
            expected.add(file(projectId, ProjectFileType.PROPOSAL));
            for (int index = 0; index < additionalCount; index++) {
                String key = upload(projectId, ProjectFileType.ADDITIONAL, "extra-" + index + ".pdf", "UPLOADED");
                expected.add(snapshot("ADDITIONAL", key));
            }
            assertThat(service.completeUploads(userId, projectId).block(TIMEOUT))
                    .isEqualTo(ProjectStatus.PROCESSING);
            var job = findJob(projectId);
            assertThat(job.status()).isEqualTo("PENDING");
            assertThat(mapper.readTree(job.files())).isEqualTo(mapper.valueToTree(expected));
            service.completeUploads(userId, projectId).block(TIMEOUT);
            assertThat(findJob(projectId)).isEqualTo(job);
        }

        @Test
        @DisplayName("복수 RFP를 모두 작업에 저장하고 반복 완료 요청은 스냅샷을 보존한다")
        void snapshotsAllRfpsInStableOrder() {
            long projectId = createProject(ProjectStatus.UPLOADING);
            uploadRequiredFiles(projectId);
            String extraKey = upload(projectId, ProjectFileType.RFP, "extra.pdf", "UPLOADED");
            String proposalKey = upload(projectId, ProjectFileType.PROPOSAL, "appendix.pdf", "UPLOADED");
            upload(projectId, ProjectFileType.EXPECTED_QA);
            upload(projectId, ProjectFileType.ADDITIONAL);

            assertThat(service.completeUploads(userId, projectId).block(TIMEOUT))
                    .isEqualTo(ProjectStatus.PROCESSING);
            var job = findJob(projectId);
            assertThat(mapper.readTree(job.files())).isEqualTo(mapper.valueToTree(List.of(
                    file(projectId, ProjectFileType.RFP),
                    snapshot("RFP", extraKey),
                    file(projectId, ProjectFileType.PROPOSAL),
                    snapshot("PROPOSAL", proposalKey),
                    file(projectId, ProjectFileType.EXPECTED_QA),
                    file(projectId, ProjectFileType.ADDITIONAL))));
            service.completeUploads(userId, projectId).block(TIMEOUT);
            assertThat(findJob(projectId)).isEqualTo(job);
        }
    }

    @Nested
    @DisplayName("필수 파일·진행 중 업로드 검증")
    class FileValidation {

        @Test
        @DisplayName("필수 파일이 부족하면 업로드 상태를 유지하고 작업을 생성하지 않는다")
        void missingFileLeavesProjectUploadingWithoutJob() {
            long projectId = createProject(ProjectStatus.UPLOADING);
            upload(projectId, ProjectFileType.PROPOSAL);

            assertThatThrownBy(() -> service.completeUploads(userId, projectId).block(TIMEOUT))
                    .isInstanceOfSatisfying(ResponseStatusException.class,
                            error -> assertThat(error.getStatusCode().value()).isEqualTo(409));
            assertThat(projectStatus(projectId)).isEqualTo("UPLOADING");
            assertThat(findJob(projectId)).isNull();
        }

        @Test
        @DisplayName("RFP만 세 개 등록하면 제안서 누락으로 완료를 거절한다")
        void rejectsThreeRfpsWithoutProposal() {
            long projectId = createProject(ProjectStatus.UPLOADING);
            for (int index = 0; index < 3; index++) {
                upload(projectId, ProjectFileType.RFP,
                        "rfp-" + index + ".pdf", "UPLOADED");
            }
            assertCompletionRejected(projectId);
        }

        @Test
        @DisplayName("파일이 하나도 없으면 완료를 거절한다")
        void rejectsEmptyProject() {
            assertCompletionRejected(createProject(ProjectStatus.UPLOADING));
        }

        @ParameterizedTest(name = "{index}. {0}")
        @MethodSource("com.ptssam.backendapi.domain.projects.ProjectCompletionTest#pendingFileCases")
        @DisplayName("필수·선택 파일 어느 것이든 업로드 중이면 완료를 거절한다")
        void rejectsAnyPendingFile(ProjectFileType type) {
            long projectId = createProject(ProjectStatus.UPLOADING);
            uploadRequiredFiles(projectId);
            String pendingKey = null;
            if (type == ProjectFileType.PROPOSAL) {
                database.sql("""
                        UPDATE project_files SET status = 'UPLOADING'
                        WHERE project_id = :id AND file_type = 'PROPOSAL'
                        """).bind("id", projectId).then().block(TIMEOUT);
            } else {
                pendingKey = upload(projectId, type, "pending.pdf", "UPLOADING");
            }
            assertCompletionRejected(projectId);
            database.sql("UPDATE project_files SET status = 'UPLOADED' WHERE project_id = :id AND status = 'UPLOADING'")
                    .bind("id", projectId).then().block(TIMEOUT);
            assertThat(service.completeUploads(userId, projectId).block(TIMEOUT)).isEqualTo(ProjectStatus.PROCESSING);
            var job = findJob(projectId);
            assertThat(job.status()).isEqualTo("PENDING");
            if (type == ProjectFileType.ADDITIONAL) {
                assertThat(mapper.readTree(job.files())).isEqualTo(mapper.valueToTree(List.of(
                        file(projectId, ProjectFileType.RFP), file(projectId, ProjectFileType.PROPOSAL),
                        snapshot("ADDITIONAL", pendingKey))));
            }
        }
    }

    static Stream<Named<Boolean>> claimOrders() {
        return Stream.of(Named.of("기존 문서 분석 선점 먼저", true), Named.of("최초 위원 초안 선점 먼저", false));
    }

    static Stream<Named<Boolean>> completionOrders() {
        return Stream.of(Named.of("제출 확정 먼저", true), Named.of("전체 임베딩 먼저", false));
    }

    private Mono<List<UUID>> claimDrafts(long project) {
        return jobs.claimInitialDrafts(50, 4, Duration.ofMinutes(1), Duration.ofMinutes(2), false)
                .filter(job -> job.projectId() == project).map(job -> job.claim().jobId()).collectList();
    }

    private void assertCompletionRejected(long projectId) {
        assertThatThrownBy(() -> service.completeUploads(userId, projectId).block(TIMEOUT))
                .isInstanceOfSatisfying(ResponseStatusException.class,
                        error -> assertThat(error.getStatusCode().value()).isEqualTo(409));
        assertThat(projectStatus(projectId)).isEqualTo("UPLOADING");
        assertThat(findJob(projectId)).isNull();
    }

    private long createProject(ProjectStatus status) {
        return createProject(status, "Document processing");
    }

    private long createProject(ProjectStatus status, String title) {
        return database.sql("""
                INSERT INTO projects (user_id, title, status)
                VALUES (:userId, :title, CAST(:status AS project_status))
                RETURNING id
                """)
                .bind("userId", userId).bind("title", title).bind("status", status.name())
                .mapValue(Long.class).one().block(TIMEOUT);
    }

    private void uploadRequiredFiles(long projectId) {
        upload(projectId, ProjectFileType.RFP);
        upload(projectId, ProjectFileType.PROPOSAL);
    }

    private void upload(long projectId, ProjectFileType type) {
        upload(projectId, type, "test.pdf", "UPLOADED");
    }

    private String upload(long projectId, ProjectFileType type, String name, String status) {
        return ProjectFileFixtures.insertPdf(database, projectId, type.name(), name, status);
    }

    private Map<String, String> file(long projectId, ProjectFileType type) {
        String key = database.sql("""
                SELECT storage_key FROM project_files
                WHERE project_id = :id AND file_type = CAST(:type AS project_file_type)
                ORDER BY id LIMIT 1
                """).bind("id", projectId).bind("type", type.name())
                .mapValue(String.class).one().block(TIMEOUT);
        return snapshot(type.name(), key);
    }

    private Map<String, String> snapshot(String type, String key) {
        String id = database.sql("SELECT id::text FROM project_files WHERE storage_key = :key")
                .bind("key", key).mapValue(String.class).one().block(TIMEOUT);
        return Map.of("fileId", id, "fileType", type, "storageKey", key);
    }

    private String projectStatus(long projectId) {
        return database.sql("SELECT status::text FROM projects WHERE id = :projectId")
                .bind("projectId", projectId).mapValue(String.class).one().block(TIMEOUT);
    }

    private StoredJob findJob(long projectId) {
        return database.sql("""
                SELECT job_id, status, files::text AS files
                FROM project_document_jobs WHERE project_id = :projectId
                """)
                .bind("projectId", projectId)
                .map((row, metadata) -> new StoredJob(row.get("job_id", UUID.class),
                        row.get("status", String.class), row.get("files", String.class)))
                .one().block(TIMEOUT);
    }

    private record StoredJob(UUID id, String status, String files) {}

    static Stream<Named<ProjectFileType>> pendingFileCases() {
        return java.util.Arrays.stream(ProjectFileType.values())
                .map(type -> Named.of(switch (type) {
                    case RFP -> "RFP 업로드 중";
                    case PROPOSAL -> "제안서 업로드 중";
                    case EXPECTED_QA -> "예상 Q&A 업로드 중";
                    case ADDITIONAL -> "추가자료 업로드 중";
                }, type));
    }
}
