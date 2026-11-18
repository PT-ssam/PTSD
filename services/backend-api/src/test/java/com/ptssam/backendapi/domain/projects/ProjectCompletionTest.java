package com.ptssam.backendapi.domain.projects;

import com.ptssam.backendapi.domain.projects.entity.ProjectFileType;
import com.ptssam.backendapi.domain.projects.entity.ProjectStatus;
import com.ptssam.backendapi.domain.projects.service.ProjectService;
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

    @Autowired ProjectService service;
    @Autowired DatabaseClient database;
    @Autowired ObjectMapper mapper;

    private long userId;

    @BeforeEach
    void createUser() {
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
        @ValueSource(ints = {0, 1, 3})
        @DisplayName("추가자료 0·1·복수 개 모두 등록 완료하고 전체 파일을 스냅샷에 저장한다")
        void completesWithOptionalAdditionalFiles(int additionalCount) {
            long projectId = createProject(ProjectStatus.UPLOADING);
            uploadRequiredFiles(projectId);
            var expected = new java.util.ArrayList<Map<String, String>>();
            expected.add(file(projectId, ProjectFileType.RFP));
            expected.add(file(projectId, ProjectFileType.PROPOSAL));
            for (int index = 0; index < additionalCount; index++) {
                String key = "projects/" + projectId + "/ADDITIONAL/" + index + ".pdf";
                upload(projectId, ProjectFileType.ADDITIONAL, key, "UPLOADED");
                expected.add(Map.of("fileType", "ADDITIONAL", "storageKey", key));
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
            String extraKey = "projects/" + projectId + "/RFP/extra.pdf";
            upload(projectId, ProjectFileType.RFP, extraKey, "UPLOADED");
            upload(projectId, ProjectFileType.EXPECTED_QA);
            upload(projectId, ProjectFileType.ADDITIONAL);

            assertThat(service.completeUploads(userId, projectId).block(TIMEOUT))
                    .isEqualTo(ProjectStatus.PROCESSING);
            var job = findJob(projectId);
            assertThat(mapper.readTree(job.files())).isEqualTo(mapper.valueToTree(List.of(
                    file(projectId, ProjectFileType.RFP),
                    Map.of("fileType", "RFP", "storageKey", extraKey),
                    file(projectId, ProjectFileType.PROPOSAL),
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
                        "projects/" + projectId + "/RFP/" + index + ".pdf", "UPLOADED");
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
            if (type == ProjectFileType.PROPOSAL) {
                database.sql("""
                        UPDATE project_files SET status = 'UPLOADING'
                        WHERE project_id = :id AND file_type = 'PROPOSAL'
                        """).bind("id", projectId).then().block(TIMEOUT);
            } else {
                upload(projectId, type, "projects/" + projectId + "/" + type + "/pending.pdf", "UPLOADING");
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
                        Map.of("fileType", "ADDITIONAL", "storageKey", "projects/" + projectId + "/ADDITIONAL/pending.pdf"))));
            }
        }
    }

    private void assertCompletionRejected(long projectId) {
        assertThatThrownBy(() -> service.completeUploads(userId, projectId).block(TIMEOUT))
                .isInstanceOfSatisfying(ResponseStatusException.class,
                        error -> assertThat(error.getStatusCode().value()).isEqualTo(409));
        assertThat(projectStatus(projectId)).isEqualTo("UPLOADING");
        assertThat(findJob(projectId)).isNull();
    }

    private long createProject(ProjectStatus status) {
        return database.sql("""
                INSERT INTO projects (user_id, title, status)
                VALUES (:userId, 'Document processing', CAST(:status AS project_status))
                RETURNING id
                """)
                .bind("userId", userId).bind("status", status.name())
                .mapValue(Long.class).one().block(TIMEOUT);
    }

    private void uploadRequiredFiles(long projectId) {
        upload(projectId, ProjectFileType.RFP);
        upload(projectId, ProjectFileType.PROPOSAL);
    }

    private void upload(long projectId, ProjectFileType type) {
        upload(projectId, type, file(projectId, type).get("storageKey"), "UPLOADED");
    }

    private void upload(long projectId, ProjectFileType type, String storageKey, String status) {
        database.sql("""
                INSERT INTO project_files
                    (project_id, file_type, original_name, storage_key, content_type, file_size, status)
                VALUES (:projectId, CAST(:type AS project_file_type), 'test.pdf',
                        :storageKey, 'application/pdf', 1, :status)
                """)
                .bind("projectId", projectId).bind("type", type.name())
                .bind("storageKey", storageKey).bind("status", status)
                .then().block(TIMEOUT);
    }

    private Map<String, String> file(long projectId, ProjectFileType type) {
        return Map.of("fileType", type.name(), "storageKey", "projects/" + projectId + "/" + type + "/test.pdf");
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
