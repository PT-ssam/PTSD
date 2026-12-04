package com.ptssam.backendapi.domain.projects;

import com.ptssam.backendapi.domain.personas.dto.GeneratedQuestion;
import com.ptssam.backendapi.domain.personas.dto.PersonaGenerationResult;
import com.ptssam.backendapi.domain.personas.service.PersonaResultService;
import com.ptssam.backendapi.domain.projects.dto.DocumentJobResult;
import com.ptssam.backendapi.domain.projects.dto.FileEmbeddingIndexClaim;
import com.ptssam.backendapi.domain.projects.entity.DocumentJobStatus;
import com.ptssam.backendapi.domain.projects.repository.DocumentJobRepository;
import com.ptssam.backendapi.domain.projects.repository.FileEmbeddingIndexRepository;
import com.ptssam.backendapi.domain.projects.repository.FileEmbeddingJobRepository;
import com.ptssam.backendapi.domain.projects.service.DocumentJobService;
import com.ptssam.backendapi.domain.projects.service.FileEmbeddingIndexer;
import com.ptssam.backendapi.domain.projects.service.ProjectAnalysisRetryService;
import com.ptssam.backendapi.global.security.JwtService;
import com.ptssam.backendapi.support.TestHttp;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Nested;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import com.ptssam.backendapi.domain.projects.dto.InitialDraftLookup;
import com.ptssam.backendapi.domain.projects.dto.InitialDraftResult;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.core.io.ClassPathResource;
import org.springframework.http.HttpMethod;
import org.springframework.http.MediaType;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.TestPropertySource;
import org.springframework.test.context.bean.override.mockito.MockitoBean;
import org.springframework.test.web.reactive.server.WebTestClient;
import org.springframework.transaction.ReactiveTransactionManager;
import org.springframework.transaction.reactive.TransactionalOperator;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Mono;
import reactor.core.publisher.Sinks;
import software.amazon.awssdk.services.s3.S3AsyncClient;
import software.amazon.awssdk.core.async.AsyncRequestBody;
import software.amazon.awssdk.services.s3.model.PutObjectRequest;
import software.amazon.awssdk.services.s3.model.PutObjectResponse;
import tools.jackson.databind.ObjectMapper;

import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.time.Instant;
import java.time.OffsetDateTime;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.TimeUnit;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT, properties = {
        "app.dev-seed.enabled=false",
        "app.document-jobs.dispatch.enabled=false",
        "app.document-jobs.lock-timeout-ms=30000",
        "app.file-parsing.dispatch.enabled=false",
        "app.file-embedding.dispatch.enabled=false",
        "app.file-embedding.index.enabled=true",
        "app.persona-jobs.dispatch.enabled=false",
        "app.project-analysis.retry.enabled=true",
        "aws.s3.enabled=true", "aws.s3.region=ap-northeast-2", "aws.s3.bucket=test-project-files"
})
@ActiveProfiles({"local", "test"})
@TestPropertySource("classpath:application-test.properties")
@DisplayName("[API] 프로젝트 · 분석 수동 재시도")
class ProjectAnalysisRetryIntegrationTest {
    private static final Duration TIMEOUT = Duration.ofSeconds(10);
    @Autowired DatabaseClient database;
    @Autowired ObjectMapper mapper;
    @Autowired JwtService jwt;
    @Autowired ProjectAnalysisRetryService retryService;
    @Autowired DocumentJobService documents;
    @Autowired DocumentJobRepository jobRepository;
    @Autowired FileEmbeddingIndexRepository embeddingIndexes;
    @Autowired FileEmbeddingJobRepository embeddingRepository;
    @Autowired PersonaResultService personas;
    @Autowired ReactiveTransactionManager transactionManager;
    @MockitoBean FileEmbeddingIndexer indexer;
    @MockitoBean S3AsyncClient s3;
    @LocalServerPort int port;

    private WebTestClient client;
    private long owner;
    private long project;

    @BeforeEach
    void createProject() {
        client = TestHttp.client(port, TIMEOUT);
        owner = createUser();
        project = database.sql("""
                INSERT INTO projects (user_id, title, status) VALUES (:owner, '분석 재시도', 'FAILED') RETURNING id
                """).bind("owner", owner).mapValue(Long.class).one().block(TIMEOUT);
    }

    private static final String INVALID_QA = "EXPECTED_QA_FORMAT_INVALID";

    @ParameterizedTest
    @ValueSource(booleans = {false, true})
    void preservesPermanentSubmittedFailureAndDeniesManualRetry(boolean otherFileAlreadyFailedProject) {
        long rfp = addFile("RFP");
        parsing(rfp, "FAILED");
        long qa = addFile("EXPECTED_QA");
        UUID parse = parsing(qa, "PROCESSING");
        UUID doc = draft("PENDING", 0);
        database.sql("UPDATE projects SET status='PROCESSING' WHERE id=:id").bind("id", project).then().block(TIMEOUT);
        if (otherFileAlreadyFailedProject) jobRepository.failPendingDraftsWithFailedFiles(100, true).then().block(TIMEOUT);
        documents.applyFileResult(parse, new DocumentJobResult(DocumentJobStatus.FAILED, INVALID_QA)).block(TIMEOUT);
        jobRepository.failPendingDraftsWithFailedFiles(100, true).then().block(TIMEOUT);

        assertThat(parsingState(qa)).containsEntry("error_code", INVALID_QA);
        assertThat(jobRepository.findResult(doc).block(TIMEOUT).errorCode())
                .isEqualTo(otherFileAlreadyFailedProject ? "DOCUMENT_PARSE_FAILED" : INVALID_QA);
        detail().jsonPath("$.data.errorCode").isEqualTo(INVALID_QA)
                .jsonPath("$.data.failureStage").isEqualTo("FILE_PARSING").jsonPath("$.data.canRetry").isEqualTo(false);
        post(owner, 1).expectStatus().isEqualTo(409);
        assertThat(draftState()).containsEntry("status", "FAILED").containsEntry("job_id", doc);
        assertThat(parsingState(qa)).containsEntry("status", "FAILED").containsEntry("job_id", parse);
        detail().jsonPath("$.data.analysisAttempt").isEqualTo(1);
    }

    @ParameterizedTest
    @ValueSource(strings = {"EXPECTED_QA_FORMAT_INVALID", "AI_JOB_LOST"})
    void classifiesDraftLookupByFailedJobAndOnlyDisablesPermanentRetry(String code) {
        long qa = addFile("EXPECTED_QA");
        embedding(qa, "SUCCEEDED", "SUCCEEDED");
        UUID doc = draft("DISPATCHED", 1);
        database.sql("UPDATE projects SET status='PROCESSING' WHERE id=:id").bind("id", project).then().block(TIMEOUT);
        documents.applyDraftLookup(new InitialDraftLookup(doc, project),
                new InitialDraftResult(doc, Long.toString(project), "FAILED", code, null)).block(TIMEOUT);
        boolean invalidQa = INVALID_QA.equals(code);
        detail().jsonPath("$.data.failureDetail.failedFiles.length()").isEqualTo(invalidQa ? 1 : 0)
                .jsonPath("$.data.failureDetail.successfulFileCount").isEqualTo(invalidQa ? 0 : 1)
                .jsonPath("$.data.errorCode").isEqualTo(code)
                .jsonPath("$.data.failureStage").isEqualTo(invalidQa ? "FILE_PARSING" : "INITIAL_DRAFT")
                .jsonPath("$.data.canRepairFiles").isEqualTo(invalidQa)
                .jsonPath("$.data.canRetry").isEqualTo(!invalidQa);
        if (invalidQa) {
            detail().jsonPath("$.data.failureDetail.failedFiles[0].fileId").isEqualTo(Long.toString(qa));
            post(owner, 1).expectStatus().isEqualTo(409);
        } else expectProcessing(post(owner, 1));
    }

    @ParameterizedTest
    @ValueSource(strings = {"EXPECTED_QA_FORMAT_INVALID", "AI_JOB_LOST"})
    void attributesInitialQuestionCallbackAndKeepsAttemptOnPermanentFailure(String code) {
        embedding(addFile("EXPECTED_QA"), "SUCCEEDED", "SUCCEEDED");
        draft("SUCCEEDED", 1);
        database.sql("UPDATE projects SET status='PROCESSING' WHERE id=:id").bind("id", project).then().block(TIMEOUT);
        UUID job = database.sql("""
                WITH candidate AS (INSERT INTO persona_sets(project_id) VALUES (:p) RETURNING persona_set_id)
                INSERT INTO persona_generation_jobs (persona_set_id, dispatch_attempts)
                SELECT persona_set_id, 1 FROM candidate RETURNING persona_generation_job_id
                """).bind("p", project).mapValue(UUID.class).one().block(TIMEOUT);
        personas.apply(job, new PersonaGenerationResult(1, "FAILED", null, null, code)).block(TIMEOUT);
        detail().jsonPath("$.data.failureStage").isEqualTo("QUESTION_GENERATION")
                .jsonPath("$.data.initialPersonaGeneration.errorCode").isEqualTo(code)
                .jsonPath("$.data.canRetry").isEqualTo(!INVALID_QA.equals(code));
        if (INVALID_QA.equals(code)) {
            post(owner, 1).expectStatus().isEqualTo(409);
            detail().jsonPath("$.data.analysisAttempt").isEqualTo(1);
        } else {
            expectProcessing(post(owner, 1));
        }
    }

    @Test
    void reportsOnlyConfirmedFailuresAndCompletedFilesFromTheVisibleSubmission() {
        long parse = addFile("RFP");
        parsing(parse, "FAILED"); // A failed job can lack a cause.
        long embed = addFile("EXPECTED_QA");
        embedding(embed, "FAILED", "NONE");
        long index = addFile("PROPOSAL");
        embedding(index, "SUCCEEDED", "FAILED");
        long deleted = addFile("ADDITIONAL");
        parsing(deleted, "FAILED");
        embedding(addFile("RFP"), "SUCCEEDED", "SUCCEEDED");
        embedding(addFile("RFP"), "SUCCEEDED", "NONE");
        draft("FAILED", 0);
        parsing(addFile("ADDITIONAL"), "FAILED"); // Not in the frozen submission.
        database.sql("UPDATE project_files SET deleted_at = now() WHERE id=:id").bind("id", deleted).then().block(TIMEOUT);
        database.sql("UPDATE project_files SET original_name='quoted \"표\".pdf' WHERE id=:id")
                .bind("id", embed).then().block(TIMEOUT);
        long outsider = createUser();
        long foreignProject = database.sql("""
                INSERT INTO projects(user_id,title) VALUES (:u,'other') RETURNING id
                """).bind("u", outsider).mapValue(Long.class).one().block(TIMEOUT);
        String foreignKey = ProjectFileFixtures.insertPdf(database, foreignProject, "RFP", "private.pdf", "UPLOADED");
        long foreignFile = database.sql("SELECT id FROM project_files WHERE storage_key=:key")
                .bind("key", foreignKey).mapValue(Long.class).one().block(TIMEOUT);
        parsing(foreignFile, "FAILED");
        database.sql("""
                UPDATE project_document_jobs SET files=files || jsonb_build_array(files->0,
                    jsonb_build_object('fileId',CAST(:foreign AS text))) WHERE project_id=:p
                """).bind("foreign", Long.toString(foreignFile)).bind("p", project).then().block(TIMEOUT);

        detail().jsonPath("$.data.failureDetail.fileIndexingEnabled").isEqualTo(true)
                .jsonPath("$.data.failureDetail.successfulFileCount").isEqualTo(1)
                .jsonPath("$.data.failureDetail.failedFiles.length()").isEqualTo(3)
                .jsonPath("$.data.failureDetail.failedFiles[0].fileId").isEqualTo(Long.toString(parse))
                .jsonPath("$.data.failureDetail.failedFiles[0].stage").isEqualTo("FILE_PARSING")
                .jsonPath("$.data.failureDetail.failedFiles[0].errorCode").isEmpty()
                .jsonPath("$.data.failureDetail.failedFiles[1].fileId").isEqualTo(Long.toString(embed))
                .jsonPath("$.data.failureDetail.failedFiles[1].fileType").isEqualTo("EXPECTED_QA")
                .jsonPath("$.data.failureDetail.failedFiles[1].originalName").isEqualTo("quoted \"표\".pdf")
                .jsonPath("$.data.failureDetail.failedFiles[1].stage").isEqualTo("FILE_EMBEDDING")
                .jsonPath("$.data.failureDetail.failedFiles[1].errorCode").isEqualTo("EMBEDDING_FAILED")
                .jsonPath("$.data.failureDetail.failedFiles[2].fileId").isEqualTo(Long.toString(index))
                .jsonPath("$.data.failureDetail.failedFiles[2].stage").isEqualTo("FILE_INDEXING")
                .jsonPath("$.data.failureDetail.failedFiles[2].errorCode").isEqualTo("INDEX_FAILED")
                .jsonPath("$.data.canRetry").isEqualTo(true);
        client.get().uri("/api/project/{id}", project).headers(h -> h.setBearerAuth(token(outsider)))
                .exchange().expectStatus().isNotFound();
    }

    @Test
    void resolvesLegacySubmittedStorageKeysWithoutGuessingFromFileType() {
        long file = addFile("RFP");
        parsing(file, "FAILED");
        draft("FAILED", 0);
        database.sql("UPDATE project_document_jobs SET files=jsonb_build_array((files->0)-'fileId') WHERE project_id=:p")
                .bind("p", project).then().block(TIMEOUT);
        detail().jsonPath("$.data.failureDetail.failedFiles[0].fileId").isEqualTo(Long.toString(file))
                .jsonPath("$.data.canRetry").isEqualTo(false);
        database.sql("""
                UPDATE project_document_jobs SET files='[{"fileType":"RFP","storageKey":"unresolved"}]' WHERE project_id=:p
                """).bind("p", project).then().block(TIMEOUT);
        detail().jsonPath("$.data.failureDetail").isEmpty();
    }

    private WebTestClient.BodyContentSpec detail() {
        return client.get().uri("/api/project/{id}", project).headers(h -> h.setBearerAuth(token(owner)))
                .exchange().expectStatus().isOk().expectBody();
    }

    @Test
    @DisplayName("실패한 필수 파일을 교체하고 선택 파일을 빼면 성공 결과를 보존하고 새 명단으로 제출한다")
    void repairsFailedFilesAndSubmitsReplacementSnapshot() {
        long failedRfp = addFile("RFP");
        UUID lateParsing = parsing(failedRfp, "FAILED");
        long failedQa = addFile("EXPECTED_QA");
        embedding(failedQa, "SUCCEEDED", "FAILED");
        long proposal = addFile("PROPOSAL");
        UUID preservedEmbedding = embedding(proposal, "SUCCEEDED", "SUCCEEDED");
        UUID retired = draft("FAILED", 0);
        var failedIds = List.of(Long.toString(failedRfp), Long.toString(failedQa));

        detail().jsonPath("$.data.canRepairFiles").isEqualTo(true);
        repair(createUser(), 1, failedIds).expectStatus().isNotFound();
        repair(owner, 1, List.of(Long.toString(failedRfp), Long.toString(proposal))).expectStatus().isEqualTo(409);
        repair(owner, 1, List.of(failedIds.getFirst())).expectStatus().isEqualTo(409);
        assertThat(draftState()).containsEntry("job_id", retired);
        assertThat(parsingState(failedRfp)).containsEntry("job_id", lateParsing);

        repair(owner, 1, failedIds).expectStatus().isOk().expectBody()
                .jsonPath("$.data.status").isEqualTo("UPLOADING").jsonPath("$.data.analysisAttempt").isEqualTo(2);
        repair(owner, 1, failedIds).expectStatus().isOk().expectBody().jsonPath("$.data.analysisAttempt").isEqualTo(2);
        repair(owner, 1, List.of(failedIds.getFirst())).expectStatus().isEqualTo(409);
        assertThat(draftState()).containsEntry("job_id", retired);
        assertThat(embeddingState(proposal)).containsEntry("job_id", preservedEmbedding)
                .containsEntry("index_status", "SUCCEEDED");
        assertThat(embeddingState(failedQa)).isNull();
        assertThat(database.sql("""
                SELECT count(*) FROM project_files
                WHERE project_id=:id AND deleted_at IS NOT NULL AND id IN (:rfp,:qa)
                """).bind("id", project).bind("rfp", failedRfp).bind("qa", failedQa)
                .mapValue(Long.class).one().block(TIMEOUT)).isEqualTo(2);
        projectPost(owner, "/complete?analysisAttempt=2").exchange().expectStatus().isEqualTo(409);

        upload("EXPECTED_QA", "old-qa").expectStatus().isEqualTo(409);
        upload("EXPECTED_QA?analysisAttempt=1", "old-qa").expectStatus().isEqualTo(409);
        upload("RFP?analysisAttempt=1&retryFileId=" + failedRfp, "old-rfp").expectStatus().isEqualTo(409);
        verifyNoInteractions(s3);
        client.get().uri("/api/project/{id}/files", project).headers(h -> h.setBearerAuth(token(owner)))
                .exchange().expectStatus().isOk().expectBody()
                .jsonPath("$.data.length()").isEqualTo(1)
                .jsonPath("$.data[0].fileId").isEqualTo(Long.toString(proposal));

        when(s3.putObject(any(PutObjectRequest.class), any(AsyncRequestBody.class)))
                .thenReturn(CompletableFuture.completedFuture(PutObjectResponse.builder().build()));
        byte[] body = upload("RFP?analysisAttempt=2", "replacement")
                .expectStatus().isCreated().expectBody().returnResult().getResponseBody();
        String replacement = mapper.readTree(body).path("data").path("fileId").asString();
        projectPost(owner, "/complete?analysisAttempt=2").exchange().expectStatus().isOk();

        var submitted = draftState();
        assertThat(submitted.get("job_id")).isNotEqualTo(retired);
        assertThat(mapper.readTree(submitted.get("files").toString())).extracting(item -> item.path("fileId").asString())
                .containsExactlyInAnyOrder(replacement, Long.toString(proposal));
        assertThatThrownBy(() -> documents.applyFileResult(lateParsing,
                new DocumentJobResult(DocumentJobStatus.SUCCEEDED, null)).block(TIMEOUT))
                .isInstanceOfSatisfying(ResponseStatusException.class, error -> assertThat(error.getStatusCode().value()).isEqualTo(404));
        assertThat(parsingState(Long.parseLong(replacement))).containsEntry("status", "PENDING");
        detail().jsonPath("$.data.status").isEqualTo("PROCESSING")
                .jsonPath("$.data.canRepairFiles").isEqualTo(false)
                .jsonPath("$.data.analysisAttempt").isEqualTo(2);
    }

    @Test
    @DisplayName("파일 예약이 프로젝트 잠금을 기다리는 동안 회차가 바뀌면 이전 PUT은 거절한다")
    void rejectsUploadThatPassedTheInitialCheckBeforeAttemptChanged() throws Exception {
        database.sql("UPDATE projects SET status='UPLOADING' WHERE id=:id")
                .bind("id", project).then().block(TIMEOUT);

        var changeWritten = Sinks.<Integer>one();
        var allowCommit = Sinks.<Void>empty();
        var advance = TransactionalOperator.create(transactionManager).transactional(
                database.sql("""
                        UPDATE projects SET analysis_attempt=2 WHERE id=:id RETURNING pg_backend_pid()
                        """).bind("id", project).mapValue(Integer.class).one()
                        .doOnNext(changeWritten::tryEmitValue)
                        .doOnError(changeWritten::tryEmitError)
                        .then(allowCommit.asMono())).toFuture();
        try {
            int blocker = changeWritten.asMono().block(TIMEOUT);
            var oldPut = CompletableFuture.supplyAsync(() -> upload("EXPECTED_QA?analysisAttempt=1", "old-qa")
                    .expectBody().returnResult().getStatus().value());
            assertThat(database.sql("""
                    SELECT EXISTS (SELECT 1 FROM pg_stat_activity
                        WHERE datname=current_database() AND :pid = ANY(pg_blocking_pids(pid)))
                    """).bind("pid", blocker).mapValue(Boolean.class).one()
                    .filter(Boolean.TRUE::equals).repeatWhenEmpty(retry -> retry.delayElements(Duration.ofMillis(20)))
                    .block(TIMEOUT)).isTrue();
            allowCommit.tryEmitEmpty();
            advance.get(TIMEOUT.toSeconds(), TimeUnit.SECONDS);
            assertThat(oldPut.get(TIMEOUT.toSeconds(), TimeUnit.SECONDS)).isEqualTo(409);
            verifyNoInteractions(s3);
            assertThat(database.sql("SELECT count(*) FROM project_files WHERE project_id=:id")
                    .bind("id", project).mapValue(Long.class).one().block(TIMEOUT)).isZero();
        } finally {
            allowCommit.tryEmitEmpty();
        }
    }

    @Test
    @DisplayName("초안에서 예상 Q&A 오류가 확정된 경우 기존 완료 요청과 정상 파일 취소를 막고 같은 제안으로 다시 제출한다")
    void repairsExpectedQaRejectedByDraft() {
        long rfp = addFile("RFP");
        long proposal = addFile("PROPOSAL");
        embedding(rfp, "SUCCEEDED", "SUCCEEDED");
        embedding(proposal, "SUCCEEDED", "SUCCEEDED");
        long failedQa = addFile("EXPECTED_QA");
        UUID oldEmbedding = embedding(failedQa, "SUCCEEDED", "SUCCEEDED");
        UUID oldDraft = draft("FAILED", 1);
        database.sql("UPDATE project_document_jobs SET error_code=:code WHERE project_id=:id")
                .bind("id", project).bind("code", INVALID_QA).then().block(TIMEOUT);

        detail().jsonPath("$.data.failureDetail.failedFiles[0].fileId").isEqualTo(Long.toString(failedQa))
                .jsonPath("$.data.canRepairFiles").isEqualTo(true);
        repair(owner, 1, List.of(Long.toString(failedQa))).expectStatus().isOk();
        projectPost(owner, "/complete").exchange().expectStatus().isEqualTo(409);
        projectPost(owner, "/complete?analysisAttempt=1").exchange().expectStatus().isEqualTo(409);
        mutate(HttpMethod.DELETE, owner, "/files/" + proposal).exchange().expectStatus().isEqualTo(409);
        client.get().uri("/api/project/{id}/files", project).headers(h -> h.setBearerAuth(token(owner)))
                .exchange().expectStatus().isOk().expectBody()
                .jsonPath("$.data[*].lockedDuringRepair").isEqualTo(List.of(true, true));
        assertThatThrownBy(() -> documents.applyFileEmbeddingResult(oldEmbedding,
                new DocumentJobResult(DocumentJobStatus.SUCCEEDED, null)).block(TIMEOUT))
                .isInstanceOfSatisfying(ResponseStatusException.class, error -> assertThat(error.getStatusCode().value()).isEqualTo(404));

        projectPost(owner, "/complete?analysisAttempt=2").exchange().expectStatus().isOk();
        assertThat(draftState().get("job_id")).isNotEqualTo(oldDraft);
        assertThat(mapper.readTree(draftState().get("files").toString())).extracting(item -> item.path("fileId").asString())
                .containsExactlyInAnyOrder(Long.toString(rfp), Long.toString(proposal));
    }

    @Test
    @DisplayName("전송한 초안 작업의 실패는 자료 수정으로 처리할 수 없고 잘못된 파일 ID는 400을 반환한다")
    void rejectsNonFileFailureAndInvalidIds() {
        long rfp = addFile("RFP");
        parsing(rfp, "FAILED");
        UUID draftJob = draft("FAILED", 1);
        String fileId = Long.toString(rfp);

        detail().jsonPath("$.data.canRepairFiles").isEqualTo(false);
        repair(owner, 1, List.of(fileId)).expectStatus().isEqualTo(409);
        repair(owner, 1, List.of(fileId, fileId)).expectStatus().isBadRequest();
        repair(owner, 1, List.of(1.9)).expectStatus().isBadRequest();
        assertThat(draftState()).containsEntry("job_id", draftJob);
    }

    @Test
    @DisplayName("같은 실패 회차를 동시에 요청해도 분석 회차는 한 번만 증가한다")
    void retriesOnceAndDoesNotRestartASecondFailureOnReplay() {
        long file = addFile("RFP");
        UUID previous = parsing(file, "FAILED");
        UUID draft = draft("FAILED", 0);

        client.get().uri("/api/project/{id}", project).headers(headers -> headers.setBearerAuth(token(owner)))
                .exchange().expectStatus().isOk().expectBody()
                .jsonPath("$.data.analysisAttempt").isEqualTo(1)
                .jsonPath("$.data.canRetry").isEqualTo(true);

        var first = CompletableFuture.runAsync(() -> expectProcessing(post(owner, 1)));
        var second = CompletableFuture.runAsync(() -> expectProcessing(post(owner, 1)));
        CompletableFuture.allOf(first, second).orTimeout(10, java.util.concurrent.TimeUnit.SECONDS).join();

        var job = parsingState(file);
        assertThat(job.get("job_id")).isNotEqualTo(previous);
        assertThat(job).containsEntry("status", "PENDING").containsEntry("dispatch_attempts", 0);
        assertThat(job.get("doc_json_key")).isEqualTo("projects/%d/files/%d/file-jobs/v1/retries/%s/parsed/doc.json"
                .formatted(project, file, job.get("job_id")));
        assertThat(draftState()).containsEntry("job_id", draft).containsEntry("status", "PENDING");

        var late = new DocumentJobResult(DocumentJobStatus.SUCCEEDED, null);
        assertThatThrownBy(() -> documents.applyFileResult(previous, late).block(TIMEOUT))
                .isInstanceOfSatisfying(ResponseStatusException.class, error ->
                        assertThat(error.getStatusCode().value()).isEqualTo(404));

        database.sql("UPDATE projects SET status = 'FAILED' WHERE id = :id")
                .bind("id", project).then().block(TIMEOUT);
        database.sql("UPDATE project_document_jobs SET status = 'FAILED' WHERE project_id = :id")
                .bind("id", project).then().block(TIMEOUT);
        post(owner, 1).expectStatus().isOk().expectBody()
                .jsonPath("$.data.status").isEqualTo("FAILED").jsonPath("$.data.analysisAttempt").isEqualTo(2);
        assertThat(parsingState(file).get("job_id")).isEqualTo(job.get("job_id"));
    }

    @Test
    @DisplayName("임베딩과 적재 실패만 다시 예약하고 성공 파일과 기존 제출 목록을 보존한다")
    void preservesSuccessfulArtifactsAndRetriesFailedStages() {
        long embed = addFile("RFP");
        long index = addFile("RFP");
        long success = addFile("PROPOSAL");
        long invalid = addFile("RFP");
        UUID previous = embedding(embed, "FAILED", "NONE");
        UUID indexId = embedding(index, "SUCCEEDED", "FAILED");
        UUID successId = embedding(success, "SUCCEEDED", "SUCCEEDED");
        UUID invalidId = embedding(invalid, "SUCCEEDED", "FAILED");
        database.sql("""
                UPDATE project_file_embedding_jobs SET index_error_code='INVALID_EMBEDDING_ARTIFACT' WHERE job_id=:job
                """).bind("job", invalidId).then().block(TIMEOUT);
        var parsed = parsingState(invalid);
        draft("FAILED", 0);
        var frozenFiles = draftState().get("files");
        detail().jsonPath("$.data.failureStage").isEqualTo("FILE_EMBEDDING");

        expectProcessing(post(owner, 1));

        assertThat(embeddingState(embed)).containsEntry("status", "PENDING").doesNotContainEntry("job_id", previous);
        assertThat(embeddingState(index)).containsEntry("status", "SUCCEEDED").containsEntry("job_id", indexId)
                .containsEntry("index_status", "PENDING").containsEntry("artifact_key", "embeddings/" + index + ".json");
        assertThat(embeddingState(success)).containsEntry("job_id", successId).containsEntry("index_status", "SUCCEEDED");
        var regenerated = embeddingState(invalid);
        assertThat(regenerated).containsEntry("status", "PENDING").doesNotContainEntry("job_id", invalidId);
        assertThat(regenerated.get("artifact_key")).isNull();
        assertThat(regenerated.get("index_status")).isNull();
        assertThat(parsingState(invalid)).isEqualTo(parsed);
        assertThat(draftState().get("files")).isEqualTo(frozenFiles);
        assertThatThrownBy(() -> documents.applyFileEmbeddingResult(previous,
                new DocumentJobResult(DocumentJobStatus.SUCCEEDED, null)).block(TIMEOUT))
                .isInstanceOfSatisfying(ResponseStatusException.class, error ->
                        assertThat(error.getStatusCode().value()).isEqualTo(404));
    }

    @Test
    @DisplayName("크기 초과 파일이 있으면 나머지 실패 작업까지 재예약하지 않는다")
    void rejectsRetryWhenSubmittedEmbeddingExceedsIndexLimit() {
        long oversized = addFile("RFP");
        UUID oversizedJob = embedding(oversized, "SUCCEEDED", "FAILED");
        markOversizedArtifact(oversizedJob);
        long failed = addFile("PROPOSAL");
        UUID failedParsing = parsing(failed, "FAILED");
        UUID draft = draft("FAILED", 0);

        client.get().uri("/api/project/{id}", project).headers(headers -> headers.setBearerAuth(token(owner)))
                .exchange().expectStatus().isOk().expectBody()
                .jsonPath("$.data.canRetry").isEqualTo(false);
        detail().jsonPath("$.data.failureStage").isEqualTo("FILE_INDEXING");
        post(owner, 1).expectStatus().isEqualTo(409).expectBody()
                .jsonPath("$.message").isEqualTo("분석 결과가 너무 큽니다. 제안 수정에서 더 작은 파일로 교체해 주세요.");
        assertThat(embeddingState(oversized)).containsEntry("job_id", oversizedJob)
                .containsEntry("index_status", "FAILED").containsEntry("index_error_code", "EMBEDDING_ARTIFACT_TOO_LARGE")
                .containsEntry("index_attempts", 1);
        assertThat(parsingState(failed)).containsEntry("job_id", failedParsing).containsEntry("status", "FAILED");
        assertThat(draftState()).containsEntry("job_id", draft).containsEntry("status", "FAILED");
        assertThat(database.sql("SELECT analysis_attempt FROM projects WHERE id=:project")
                .bind("project", project).mapValue(Long.class).one().block(TIMEOUT)).isEqualTo(1L);
    }

    @Test
    @DisplayName("적재 워커가 크기 초과를 확정하는 동안 수동 재시도는 기다린 뒤 다른 작업도 보존한다")
    void waitsForOversizedIndexResultBeforeSchedulingAnyRetries() {
        long oversized = addFile("RFP");
        UUID oversizedJob = embedding(oversized, "SUCCEEDED", "FAILED");
        OffsetDateTime lease = database.sql("""
                UPDATE project_file_embedding_jobs
                SET index_status='PENDING', index_error_code=NULL, next_index_at=now()
                WHERE job_id=:job RETURNING next_index_at
                """).bind("job", oversizedJob).mapValue(OffsetDateTime.class).one().block(TIMEOUT);
        long failed = addFile("PROPOSAL");
        UUID failedParsing = parsing(failed, "FAILED");
        UUID draft = draft("FAILED", 0);
        var claim = new FileEmbeddingIndexClaim(oversizedJob, "embeddings/" + oversized + ".json", project,
                oversized, null, 1, lease);

        var resultWritten = Sinks.<Integer>one();
        var allowCommit = Sinks.<Void>empty();
        var worker = TransactionalOperator.create(transactionManager).transactional(
                database.sql("SELECT pg_backend_pid()").mapValue(Integer.class).one()
                        .flatMap(pid -> embeddingIndexes.recordFailure(claim,
                                        FileEmbeddingIndexRepository.ARTIFACT_TOO_LARGE, Duration.ZERO, false)
                                .doOnNext(updated -> {
                                    assertThat(updated).isEqualTo(1L);
                                    resultWritten.tryEmitValue(pid);
                                })
                                .then(allowCommit.asMono()))
                        .doOnError(resultWritten::tryEmitError)).toFuture();
        try {
            int workerPid = resultWritten.asMono().block(TIMEOUT);
            var response = CompletableFuture.supplyAsync(() -> post(owner, 1).expectBody().returnResult().getStatus());
            assertThat(database.sql("""
                    SELECT EXISTS (SELECT 1 FROM pg_stat_activity
                        WHERE datname=current_database() AND :pid = ANY(pg_blocking_pids(pid)))
                    """).bind("pid", workerPid).mapValue(Boolean.class).one()
                    .filter(Boolean.TRUE::equals).repeatWhenEmpty(retry -> retry.delayElements(Duration.ofMillis(20)))
                    .block(TIMEOUT)).isTrue();
            allowCommit.tryEmitEmpty();
            worker.orTimeout(TIMEOUT.toSeconds(), java.util.concurrent.TimeUnit.SECONDS).join();
            assertThat(response.orTimeout(TIMEOUT.toSeconds(), java.util.concurrent.TimeUnit.SECONDS).join().value())
                    .isEqualTo(409);
        } finally {
            allowCommit.tryEmitEmpty();
        }

        assertThat(parsingState(failed)).containsEntry("job_id", failedParsing).containsEntry("status", "FAILED");
        assertThat(draftState()).containsEntry("job_id", draft).containsEntry("status", "FAILED");
        assertThat(embeddingState(oversized)).containsEntry("index_status", "FAILED")
                .containsEntry("index_error_code", FileEmbeddingIndexRepository.ARTIFACT_TOO_LARGE);
        assertThat(database.sql("SELECT analysis_attempt FROM projects WHERE id=:project")
                .bind("project", project).mapValue(Long.class).one().block(TIMEOUT)).isEqualTo(1L);
    }

    @Test
    @DisplayName("전송한 초안은 작업 ID를 교체하고 새 파싱 경로를 최초 위원 요청에 사용한다")
    void replacesDispatchedDraftAndUsesTheNewFilePath() {
        long file = addFile("RFP");
        UUID embedding = embedding(file, "SUCCEEDED", "SUCCEEDED");
        String key = "projects/" + project + "/files/" + file + "/file-jobs/v1/retries/" + UUID.randomUUID() + "/parsed/doc.json";
        database.sql("UPDATE project_file_parsing_jobs SET doc_json_key = :key WHERE file_id = :file")
                .bind("key", key).bind("file", file).then().block(TIMEOUT);
        UUID previous = draft("FAILED", 1);
        var created = (OffsetDateTime) draftState().get("created_at");

        expectProcessing(post(owner, 1));
        var updated = draftState();
        assertThat(updated.get("job_id")).isNotEqualTo(previous);
        assertThat(updated).containsEntry("status", "PENDING");
        assertThat(updated.get("initial_draft_request")).isNull();
        assertThat((OffsetDateTime) updated.get("created_at")).isAfter(created);
        var files = jobRepository.findDraftFiles((UUID) updated.get("job_id")).collectList().block(TIMEOUT);
        assertThat(files).singleElement().satisfies(value -> {
            assertThat(value.embeddingJobId()).isEqualTo(embedding);
            assertThat(value.docJsonKey()).isEqualTo(key);
        });
        var dispatch = documents.claimInitialDrafts(100, 4, Duration.ofSeconds(5), Duration.ofSeconds(10))
                .block(TIMEOUT).stream().filter(item -> item.claim().jobId().equals(updated.get("job_id")))
                .findFirst().orElseThrow();
        assertThat(Instant.parse(mapper.readTree(dispatch.requestBody()).path("submittedAt").asString()))
                .isAfter(created.toInstant());
        assertThatThrownBy(() -> documents.registerDrafts(project, List.of(), previous).block(TIMEOUT))
                .isInstanceOfSatisfying(ResponseStatusException.class, error ->
                        assertThat(error.getStatusCode().value()).isEqualTo(409));
        assertThat(draftState()).containsEntry("job_id", updated.get("job_id")).containsEntry("status", "PENDING");
        assertThat(database.sql("SELECT count(*) FROM persona_sets WHERE project_id=:id")
                .bind("id", project).mapValue(Long.class).one().block(TIMEOUT)).isZero();
    }

    @Test
    @DisplayName("기존 S3 경로만 있는 초안 재시도도 새 제출 시간을 전송한다")
    void ordersReplacementDraftEvenWithoutVersionedFilePaths() {
        embedding(addFile("RFP"), "SUCCEEDED", "SUCCEEDED");
        draft("FAILED", 1);
        var previous = (OffsetDateTime) draftState().get("created_at");

        expectProcessing(post(owner, 1));
        var jobId = draftState().get("job_id");
        var claim = documents.claimInitialDrafts(100, 4, Duration.ofSeconds(5), Duration.ofSeconds(10))
                .block(TIMEOUT).stream().filter(value -> value.claim().jobId().equals(jobId)).findFirst().orElseThrow();
        var body = mapper.readTree(claim.requestBody());
        assertThat(Instant.parse(body.path("submittedAt").asString())).isAfter(previous.toInstant());
        assertThat(body.path("files").path(0).has("docJsonKey")).isFalse();
    }

    @Test
    @DisplayName("재파싱 경로를 임베딩 요청과 적재 예약에서 함께 사용한다")
    void embedsAndIndexesFromRetriedParsingNamespace() {
        long file = addFile("RFP");
        parsing(file, "FAILED");
        draft("FAILED", 0);
        expectProcessing(post(owner, 1));
        var parsing = parsingState(file);
        UUID parseId = (UUID) parsing.get("job_id");
        String parsedKey = (String) parsing.get("doc_json_key");

        database.sql("UPDATE project_file_parsing_jobs SET status='PROCESSING', dispatch_attempts=1 WHERE job_id=:id")
                .bind("id", parseId).then().block(TIMEOUT);
        documents.applyFileResult(parseId, new DocumentJobResult(DocumentJobStatus.SUCCEEDED, null)).block(TIMEOUT);
        UUID embeddingId = (UUID) embeddingState(file).get("job_id");
        var dispatch = embeddingRepository.claimDue(100, 4, Duration.ofSeconds(5))
                .filter(claim -> claim.claim().jobId().equals(embeddingId)).single().block(TIMEOUT);
        assertThat(dispatch.docJsonKey()).isEqualTo(parsedKey);
        documents.applyFileEmbeddingResult(embeddingId, new DocumentJobResult(DocumentJobStatus.SUCCEEDED, null))
                .block(TIMEOUT);
        String prefix = parsedKey.substring(0, parsedKey.lastIndexOf("parsed/doc.json"));
        assertThat(embeddingState(file)).containsEntry("index_status", "PENDING")
                .containsEntry("artifact_key", prefix + "embeddings/" + embeddingId + ".json");
    }

    @Test
    @DisplayName("질문 생성은 기존 구성을 재사용하고 이전 시도의 콜백과 접수 거절을 차단한다")
    void retriesInitialQuestionsAndFencesOldResults() {
        embedding(addFile("RFP"), "SUCCEEDED", "SUCCEEDED");
        UUID documentId = draft("SUCCEEDED", 1);
        UUID job = database.sql("""
                WITH candidate AS (INSERT INTO persona_sets (project_id) VALUES (:id) RETURNING persona_set_id)
                INSERT INTO persona_generation_jobs (persona_set_id, status, completed_at, error_code, dispatch_attempts)
                SELECT persona_set_id, 'FAILED', now(), 'GENERATION_FAILED', 1 FROM candidate
                RETURNING persona_generation_job_id
                """).bind("id", project).mapValue(UUID.class).one().block(TIMEOUT);
        List<Long> members = database.sql("""
                WITH inserted AS (
                    INSERT INTO personas(project_id, name, persona_position_id, persona_field_id,
                                         persona_gender_id, persona_affinity_id)
                    SELECT :project, f.name, (SELECT min(persona_position_id) FROM persona_positions), f.persona_field_id,
                           (SELECT min(persona_gender_id) FROM persona_genders),
                           (SELECT min(persona_affinity_id) FROM persona_affinities)
                    FROM persona_fields f WHERE f.required_for_initial
                    RETURNING persona_id
                )
                INSERT INTO persona_set_members(persona_set_id, persona_id, display_order)
                SELECT j.persona_set_id, i.persona_id, row_number() OVER (ORDER BY i.persona_id) - 1
                FROM inserted i CROSS JOIN persona_generation_jobs j WHERE j.persona_generation_job_id=:job
                RETURNING persona_id
                """).bind("project", project).bind("job", job).mapValue(Long.class).all().collectList().block(TIMEOUT);

        detail().jsonPath("$.data.failureStage").isEqualTo("QUESTION_GENERATION");
        expectProcessing(post(owner, 1));
        assertThat(draftState()).containsEntry("job_id", documentId).containsEntry("status", "SUCCEEDED");
        database.sql("""
                UPDATE persona_generation_jobs SET dispatch_attempts = 1, dispatch_rejection_retry_at = now()
                WHERE persona_generation_job_id = :job
                """).bind("job", job).then().block(TIMEOUT);
        personas.applyDispatchRejection(job, 1).block(TIMEOUT);
        assertThatThrownBy(() -> personas.apply(job,
                new PersonaGenerationResult(1, "FAILED", null, null, "OLD_RESULT")).block(TIMEOUT))
                .isInstanceOfSatisfying(ResponseStatusException.class, error ->
                        assertThat(error.getStatusCode().value()).isEqualTo(409));
        assertThat(database.sql("""
                SELECT status::text, attempt_no FROM persona_generation_jobs WHERE persona_generation_job_id = :job
                """).bind("job", job).fetch().one().block(TIMEOUT))
                .containsEntry("status", "PENDING").containsEntry("attempt_no", 2);
        var generated = members.stream().map(member -> new PersonaGenerationResult.Member(member, "위험을 검토해",
                List.of(GeneratedQuestion.fromLegacyText("일정을 어떻게 관리하나요?")))).toList();
        personas.apply(job, new PersonaGenerationResult(2, "SUCCEEDED", "test", generated, null)).block(TIMEOUT);
        client.get().uri("/api/project/{id}", project).headers(headers -> headers.setBearerAuth(token(owner)))
                .exchange().expectStatus().isOk().expectBody()
                .jsonPath("$.data.status").isEqualTo("READY").jsonPath("$.data.canRetry").isEqualTo(false);
    }

    @Test
    @DisplayName("재예약과 프로젝트 상태 변경을 함께 롤백한다")
    void rollsBackJobAndProjectTogether() {
        long file = addFile("RFP");
        UUID previous = parsing(file, "FAILED");
        UUID document = draft("FAILED", 0);

        var rollback = retryService.retry(owner, project, 1)
                .then(Mono.error(new IllegalStateException("의도적인 롤백")));
        assertThatThrownBy(() -> TransactionalOperator.create(transactionManager).transactional(rollback).block(TIMEOUT))
                .isInstanceOf(IllegalStateException.class).hasMessage("의도적인 롤백");
        assertThat(parsingState(file)).containsEntry("job_id", previous).containsEntry("status", "FAILED");
        assertThat(draftState()).containsEntry("job_id", document).containsEntry("status", "FAILED");
        assertThat(database.sql("SELECT status::text, analysis_attempt FROM projects WHERE id=:id")
                .bind("id", project).fetch().one().block(TIMEOUT))
                .containsEntry("status", "FAILED").containsEntry("analysis_attempt", 1L);
    }

    @Test
    @DisplayName("다른 소유자·휴지통·오래된 회차·소수 입력을 거절한다")
    void rejectsInvalidAccessAndAttempt() {
        parsing(addFile("RFP"), "FAILED");
        draft("FAILED", 0);
        post(createUser(), 1).expectStatus().isNotFound();
        post(owner, 2).expectStatus().isEqualTo(409);
        post(owner, 1.5).expectStatus().isBadRequest();
        database.sql("UPDATE projects SET deleted_at=now() WHERE id=:id").bind("id", project).then().block(TIMEOUT);
        post(owner, 1).expectStatus().isNotFound();
    }

    @Nested
    @TestPropertySource(properties = "app.project-analysis.retry.enabled=false")
    @DisplayName("배포 플래그 OFF")
    class FeatureDisabled {
        @Test
        @DisplayName("실패 프로젝트라도 canRetry가 꺼지고 직접 요청은 503으로 거절한다")
        void preventsManualJobs() {
            long file = addFile("RFP");
            UUID previous = parsing(file, "FAILED");
            UUID job = draft("FAILED", 0);
            client.get().uri("/api/project/{id}", project).headers(headers -> headers.setBearerAuth(token(owner)))
                    .exchange().expectStatus().isOk().expectBody().jsonPath("$.data.canRetry").isEqualTo(false);
            post(owner, 1).expectStatus().isEqualTo(503);
            assertThat(parsingState(file)).containsEntry("job_id", previous).containsEntry("status", "FAILED");
            assertThat(draftState()).containsEntry("job_id", job).containsEntry("status", "FAILED");
        }

        @Test
        @DisplayName("롤백 점검은 질문만 재시도하는 작업에 늦은 결과가 올 수 있으면 실패한다")
        void waitsForQuestionOnlyRetryBeforeRollback() throws java.io.IOException {
            var guard = new ClassPathResource("db/maintenance/check-project-analysis-retry-drained.sql")
                    .getContentAsString(StandardCharsets.UTF_8);
            UUID job = database.sql("""
                    WITH candidate AS (INSERT INTO persona_sets(project_id) VALUES (:project) RETURNING persona_set_id)
                    INSERT INTO persona_generation_jobs(persona_set_id, attempt_no)
                    SELECT persona_set_id, 2 FROM candidate RETURNING persona_generation_job_id
                    """).bind("project", project).mapValue(UUID.class).one().block(TIMEOUT);

            // 분석 재시도를 한 적 없는 프로젝트의 작업은 점검 대상이 아니다.
            database.sql(guard).then().block(TIMEOUT);
            database.sql("UPDATE projects SET analysis_attempt=2 WHERE id=:project")
                    .bind("project", project).then().block(TIMEOUT);
            assertThatThrownBy(() -> database.sql(guard).then().block(TIMEOUT))
                    .hasStackTraceContaining("Pending project analysis retries: questions=1");
            database.sql("UPDATE persona_generation_jobs SET status='DISPATCHED' WHERE persona_generation_job_id=:job")
                    .bind("job", job).then().block(TIMEOUT);
            assertThatThrownBy(() -> database.sql(guard).then().block(TIMEOUT))
                    .hasStackTraceContaining("Pending project analysis retries: questions=1");

            database.sql("""
                    UPDATE persona_generation_jobs
                    SET status='FAILED', error_code='AI_JOB_LOST', completed_at=now(),
                        dispatch_attempts=4, next_dispatch_at=now() + interval '1 minute'
                    WHERE persona_generation_job_id=:job
                    """).bind("job", job).then().block(TIMEOUT);
            assertThatThrownBy(() -> database.sql(guard).then().block(TIMEOUT))
                    .hasStackTraceContaining("Pending project analysis retries: questions=1");

            database.sql("""
                    UPDATE persona_generation_jobs SET status='SUCCEEDED', error_code=NULL, completed_at=now()
                    WHERE persona_generation_job_id=:job
                    """).bind("job", job).then().block(TIMEOUT);
            database.sql(guard).then().block(TIMEOUT);
        }

        @Test
        @DisplayName("롤백 점검은 초안 미접수 후 늦은 결과가 올 수 있으면 실패하고 실제 실패가 확정되면 통과한다")
        void waitsForLateDraftBeforeRollback() throws java.io.IOException {
            var guard = new ClassPathResource("db/maintenance/check-project-analysis-retry-drained.sql")
                    .getContentAsString(StandardCharsets.UTF_8);
            addFile("RFP");
            UUID job = draft("FAILED", 4);
            database.sql("UPDATE projects SET analysis_attempt=2 WHERE id=:project")
                    .bind("project", project).then().block(TIMEOUT);
            database.sql("""
                    UPDATE project_document_jobs
                    SET error_code='AI_JOB_LOST', next_reconcile_at=now() + interval '1 minute'
                    WHERE job_id=:job
                    """).bind("job", job).then().block(TIMEOUT);
            assertThatThrownBy(() -> database.sql(guard).then().block(TIMEOUT))
                    .hasStackTraceContaining("Pending project analysis retries: draft=1");

            database.sql("""
                    UPDATE project_document_jobs SET error_code='AI_JOB_INTERRUPTED', next_reconcile_at=NULL
                    WHERE job_id=:job
                    """).bind("job", job).then().block(TIMEOUT);
            database.sql(guard).then().block(TIMEOUT);
        }

        @Test
        @DisplayName("휴지통 프로젝트는 점검하고 탈퇴 계정의 진행 중인 작업은 제외한다")
        void ignoresWithdrawnOwnerWhenCheckingRollback() throws java.io.IOException {
            var guard = new ClassPathResource("db/maintenance/check-project-analysis-retry-drained.sql")
                    .getContentAsString(StandardCharsets.UTF_8);
            database.sql("""
                    UPDATE projects SET analysis_attempt=2, status='PROCESSING', deleted_at=now()
                    WHERE id=:project
                    """).bind("project", project).then().block(TIMEOUT);
            assertThatThrownBy(() -> database.sql(guard).then().block(TIMEOUT))
                    .hasStackTraceContaining("Pending project analysis retries: project=1");

            database.sql("UPDATE users SET deleted_at=now() WHERE id=:owner")
                    .bind("owner", owner).then().block(TIMEOUT);
            database.sql(guard).then().block(TIMEOUT);
        }
    }

    @Nested
    @TestPropertySource(properties = "app.file-embedding.index.enabled=false")
    @DisplayName("파일 적재 OFF")
    class IndexDisabled {
        @Test
        @DisplayName("이전 적재 실패는 보존하고 임베딩 성공 뒤 최초 초안을 선점한다")
        void ignoresStaleIndexFailure() {
            long oldIndex = addFile("RFP");
            UUID oldIndexJob = embedding(oldIndex, "SUCCEEDED", "FAILED");
            markOversizedArtifact(oldIndexJob);
            long active = addFile("PROPOSAL");
            UUID previous = embedding(active, "FAILED", "NONE");
            UUID draft = draft("FAILED", 0);
            expectProcessing(post(owner, 1));
            assertThat(embeddingState(oldIndex)).containsEntry("job_id", oldIndexJob).containsEntry("index_status", "FAILED");
            UUID current = (UUID) embeddingState(active).get("job_id");
            assertThat(current).isNotEqualTo(previous);
            database.sql("UPDATE project_file_embedding_jobs SET status='PROCESSING', dispatch_attempts=1 WHERE job_id=:job")
                    .bind("job", current).then().block(TIMEOUT);
            documents.applyFileEmbeddingResult(current, new DocumentJobResult(DocumentJobStatus.SUCCEEDED, null))
                    .block(TIMEOUT);
            var claimed = documents.claimInitialDrafts(100, 4, Duration.ofSeconds(5), Duration.ofSeconds(10))
                    .block(TIMEOUT).stream().map(item -> item.claim().jobId()).toList();
            assertThat(claimed).contains(draft);
            assertThat(embeddingState(oldIndex)).containsEntry("job_id", oldIndexJob).containsEntry("index_status", "FAILED");
        }
    }

    private void markOversizedArtifact(UUID job) {
        database.sql("""
                UPDATE project_file_embedding_jobs SET index_error_code='EMBEDDING_ARTIFACT_TOO_LARGE' WHERE job_id=:job
                """).bind("job", job).then().block(TIMEOUT);
    }

    private WebTestClient.ResponseSpec post(long user, Number attempt) {
        return projectPost(user, "/retry").bodyValue(Map.of("analysisAttempt", attempt)).exchange();
    }

    private WebTestClient.ResponseSpec repair(long user, Number attempt, List<?> fileIds) {
        return projectPost(user, "/repair-files").bodyValue(Map.of("analysisAttempt", attempt, "fileIds", fileIds)).exchange();
    }

    private WebTestClient.RequestBodySpec projectPost(long user, String suffix) {
        return mutate(HttpMethod.POST, user, suffix);
    }

    private WebTestClient.ResponseSpec upload(String typeAndQuery, String content) {
        // 고정 경계를 써서 HTTP 클라이언트가 이벤트 루프에서 초기화하는 난수에 의존하지 않는다.
        String uploadBody = "--repair-test\r\nContent-Disposition: form-data; name=\"file\"; filename=\"document.pdf\"\r\n"
                + "Content-Type: application/pdf\r\n\r\n%PDF-" + content + "\r\n--repair-test--\r\n";
        return mutate(HttpMethod.PUT, owner, "/files/" + typeAndQuery)
                .contentType(MediaType.parseMediaType("multipart/form-data; boundary=repair-test"))
                .bodyValue(uploadBody.getBytes(StandardCharsets.UTF_8)).exchange();
    }

    private WebTestClient.RequestBodySpec mutate(HttpMethod method, long user, String suffix) {
        var csrf = client.get().uri("/api/user/csrf").exchange().expectStatus().isOk().expectBody().returnResult();
        return client.method(method).uri("/api/project/{id}" + suffix, project)
                .headers(headers -> headers.setBearerAuth(token(user)))
                .cookie("XSRF-TOKEN", csrf.getResponseCookies().getFirst("XSRF-TOKEN").getValue())
                .header("X-XSRF-TOKEN", mapper.readTree(csrf.getResponseBody()).path("data").path("token").asString());
    }

    private void expectProcessing(WebTestClient.ResponseSpec response) {
        response.expectStatus().isAccepted().expectBody().jsonPath("$.data.status").isEqualTo("PROCESSING")
                .jsonPath("$.data.analysisAttempt").isEqualTo(2);
    }

    private String token(long user) {
        return jwt.createAccessToken(user, 0);
    }

    private long createUser() {
        return database.sql("INSERT INTO users (email,password,name) VALUES (:email,'unused','테스트') RETURNING id")
                .bind("email", UUID.randomUUID() + "@example.invalid").mapValue(Long.class).one().block(TIMEOUT);
    }

    private long addFile(String type) {
        String key = ProjectFileFixtures.insertPdf(database, project, type, UUID.randomUUID() + ".pdf", "UPLOADED");
        return database.sql("SELECT id FROM project_files WHERE storage_key = :key")
                .bind("key", key).mapValue(Long.class).one().block(TIMEOUT);
    }

    private UUID parsing(long file, String state) {
        return database.sql("""
                INSERT INTO project_file_parsing_jobs (file_id, status, dispatch_attempts) VALUES (:file, :status, 1)
                RETURNING job_id
                """).bind("file", file).bind("status", state).mapValue(UUID.class).one().block(TIMEOUT);
    }

    private UUID embedding(long file, String state, String index) {
        parsing(file, "SUCCEEDED");
        return database.sql("""
                INSERT INTO project_file_embedding_jobs (file_id, status, error_code, dispatch_attempts,
                    artifact_key, index_status, index_attempts, index_error_code, embedding_model, indexed_at)
                VALUES (:file, :state, CASE WHEN :state='FAILED' THEN 'EMBEDDING_FAILED' END, 1,
                    CASE WHEN :idx <> 'NONE' THEN 'embeddings/' || :file || '.json' END, NULLIF(:idx,'NONE'),
                    CASE WHEN :idx='NONE' THEN 0 ELSE 1 END, CASE WHEN :idx='FAILED' THEN 'INDEX_FAILED' END,
                    CASE WHEN :idx='SUCCEEDED' THEN 'test-model' END, CASE WHEN :idx='SUCCEEDED' THEN now() END)
                RETURNING job_id
                """).bind("file", file).bind("state", state).bind("idx", index).mapValue(UUID.class).one().block(TIMEOUT);
    }

    private UUID draft(String status, int dispatches) {
        return database.sql("""
                INSERT INTO project_document_jobs(project_id, status, files, dispatch_attempts, initial_draft_request)
                SELECT :project, :status, jsonb_agg(jsonb_build_object(
                    'fileId', id::text, 'fileType', file_type, 'storageKey', storage_key) ORDER BY id),
                    :dispatches, CASE WHEN :dispatches > 0 THEN '{}'::jsonb END
                FROM project_files WHERE project_id = :project
                RETURNING job_id
                """).bind("project", project).bind("status", status).bind("dispatches", dispatches)
                .mapValue(UUID.class).one().block(TIMEOUT);
    }

    private Map<String, Object> parsingState(long file) {
        return database.sql("SELECT * FROM project_file_parsing_jobs WHERE file_id=:file")
                .bind("file", file).fetch().one().block(TIMEOUT);
    }

    private Map<String, Object> embeddingState(long file) {
        return database.sql("SELECT * FROM project_file_embedding_jobs WHERE file_id=:file")
                .bind("file", file).fetch().one().block(TIMEOUT);
    }

    private Map<String, Object> draftState() {
        return database.sql("""
                SELECT job_id, status, files::text, initial_draft_request::text, created_at
                FROM project_document_jobs WHERE project_id=:id
                """).bind("id", project).fetch().one().block(TIMEOUT);
    }
}
