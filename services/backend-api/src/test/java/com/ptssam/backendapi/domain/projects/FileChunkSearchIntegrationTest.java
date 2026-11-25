package com.ptssam.backendapi.domain.projects;

import com.ptssam.backendapi.support.TestHttp;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.http.MediaType;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.TestPropertySource;
import org.springframework.test.web.reactive.server.WebTestClient;

import java.time.Duration;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.stream.IntStream;


@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT, properties = {
        "app.dev-seed.enabled=false", "app.document-jobs.callback-token=chunk-search-test",
        "app.file-embedding.index.enabled=false"
})
@ActiveProfiles({"local", "test"})
@TestPropertySource("classpath:application-test.properties")
@DisplayName("[내부 API] 프로젝트 문서 근거 청크 검색")
class FileChunkSearchIntegrationTest {
    private static final String URL = "/api/internal/project/{projectId}/chunks/search";
    private static final String TOKEN = "chunk-search-test";
    private static final String MODEL = "BAAI/bge-m3";
    private static final Duration WAIT = Duration.ofSeconds(12);
    private static final List<Float> QUERY = vector(1, 0);

    @LocalServerPort int port;
    @Autowired DatabaseClient db;
    private long owner;
    private long project;
    private long another;
    private UUID draftJob;
    private UUID otherDraftJob;

    @BeforeEach
    void createProjects() {
        owner = db.sql("INSERT INTO users(email,password,name) VALUES (:email,'unused','Owner') RETURNING id")
                .bind("email", UUID.randomUUID() + "@example.invalid")
                .mapValue(Long.class).one().block(WAIT);
        project = createProject("검색 대상");
        another = createProject("다른 프로젝트");
        draftJob = createDraftJob(project);
        otherDraftJob = createDraftJob(another);
    }

    @AfterEach
    void cleanUp() {
        db.sql("""
                DELETE FROM evaluation_jobs WHERE session_id IN (
                    SELECT id FROM sessions WHERE project_id IN (:project,:another))
                """).bind("project", project).bind("another", another).then()
                .then(db.sql("DELETE FROM sessions WHERE project_id IN (:project,:another)")
                        .bind("project", project).bind("another", another).then())
                .then(db.sql("""
                        DELETE FROM persona_generation_jobs WHERE persona_set_id IN (
                            SELECT persona_set_id FROM persona_sets WHERE project_id IN (:project,:another))
                        """).bind("project", project).bind("another", another).then())
                .then(db.sql("DELETE FROM persona_sets WHERE project_id IN (:project,:another)")
                        .bind("project", project).bind("another", another).then())
                .then(db.sql("DELETE FROM project_document_jobs WHERE project_id IN (:project,:another)")
                        .bind("project", project).bind("another", another).then())
                .then(db.sql("""
                DELETE FROM project_file_parsing_jobs WHERE file_id IN (
                    SELECT id FROM project_files WHERE project_id IN (:project, :another))
                """).bind("project", project).bind("another", another).then())
                .then(db.sql("DELETE FROM project_files WHERE project_id IN (:project,:another)")
                        .bind("project", project).bind("another", another).then())
                .then(db.sql("DELETE FROM projects WHERE id IN (:project,:another)")
                        .bind("project", project).bind("another", another).then())
                .then(db.sql("DELETE FROM users WHERE id=:id").bind("id", owner).then())
                .block(WAIT);
    }

    @Test
    @DisplayName("같은 프로젝트에서 유사도 내림차순으로 원문과 파일 출처를 반환한다")
    void ranksAndScopesChunks() {
        long target = uploadedFile(project);
        var job = indexedJob(target, MODEL);
        String lower = insertChunk(job, 0, vector(0, 1), "낮은 유사도");
        String higher = insertChunk(job, 1, QUERY, "인용할 원문");
        insertChunk(indexedJob(uploadedFile(another), MODEL), 0, QUERY, "검색되면 안 되는 원문");

        post(project, TOKEN, Map.of("model", MODEL, "queryEmbedding", QUERY, "topK", 2))
                .expectStatus().isOk().expectHeader().valueEquals("Cache-Control", "no-store")
                .expectBody().jsonPath("$.data.indexStatus").isEqualTo("READY")
                .jsonPath("$.data.chunks.length()").isEqualTo(2)
                .jsonPath("$.data.chunks[0].chunkId").isEqualTo(higher)
                .jsonPath("$.data.chunks[0].fileId").isEqualTo(Long.toString(target))
                .jsonPath("$.data.chunks[0].fileType").isEqualTo("RFP")
                .jsonPath("$.data.chunks[0].text").isEqualTo("인용할 원문")
                .jsonPath("$.data.chunks[0].score").isEqualTo(1.0)
                .jsonPath("$.data.chunks[0].sectionPath[0]").isEqualTo("사업 운영")
                .jsonPath("$.data.chunks[0].sourceRefs[0].loc.page").isEqualTo(12)
                .jsonPath("$.data.chunks[1].chunkId").isEqualTo(lower);
        post(project, TOKEN, Map.of("model", MODEL, "queryEmbedding", QUERY, "topK", 1))
                .expectStatus().isOk().expectBody().jsonPath("$.data.chunks.length()").isEqualTo(1)
                .jsonPath("$.data.chunks[0].chunkId").isEqualTo(higher);
    }

    @Test
    @DisplayName("전체 범위에 적재 전 파일이 있으면 대기 상태이며, 준비된 파일만 지정하면 검색된다")
    void waitsForSelectedFiles() {
        long ready = uploadedFile(project);
        insertChunk(indexedJob(ready, MODEL), 0, QUERY, "준비된 문서");
        uploadedFile(project);

        post(project, TOKEN, Map.of("model", MODEL, "queryEmbedding", QUERY))
                .expectStatus().isOk().expectBody().jsonPath("$.data.indexStatus").isEqualTo("PENDING")
                .jsonPath("$.data.chunks.length()").isEqualTo(0);
        post(project, TOKEN, Map.of("model", MODEL, "queryEmbedding", QUERY, "fileIds", List.of(ready)))
                .expectStatus().isOk().expectBody().jsonPath("$.data.indexStatus").isEqualTo("READY")
                .jsonPath("$.data.chunks[0].fileId").isEqualTo(Long.toString(ready));
    }

    @Test
    @DisplayName("적재 실패, 모델 불일치, 준비 후 검색 결과 0건은 구분한다")
    void distinguishesIndexStates() {
        long wrongModel = uploadedFile(project);
        indexedJob(wrongModel, "another-model");
        long failed = uploadedFile(project);
        UUID failedJob = indexedJob(failed, MODEL);
        db.sql("""
                UPDATE project_file_embedding_jobs
                SET index_status='FAILED', embedding_model=NULL, indexed_at=NULL, index_error_code='READ_FAILED'
                WHERE job_id=:id
                """).bind("id", failedJob).then().block(WAIT);
        long empty = uploadedFile(project);
        indexedJob(empty, MODEL);

        expectState(wrongModel, "MODEL_MISMATCH");
        expectState(failed, "FAILED");
        expectState(empty, "READY");
    }

    @Test
    @DisplayName("두 RFP 중 한 파일의 적재가 실패하면 준비된 원문과 실패 파일 ID·코드를 함께 반환한다")
    void returnsReadyChunksWhenOneRfpIndexFails() {
        long ready = uploadedFile(project);
        long failed = uploadedFile(project);
        String chunk = insertChunk(indexedJob(ready, MODEL), 0, vector(1, 1), "정상 RFP 원문");
        UUID failedIndex = indexedJob(failed, MODEL);
        insertChunk(failedIndex, 0, QUERY, "실패 파일에서 더 높은 유사도가 나온 청크");
        db.sql("""
                UPDATE project_file_embedding_jobs
                SET index_status='FAILED', embedding_model=NULL, indexed_at=NULL,
                    index_error_code='EMBEDDING_ARTIFACT_NOT_FOUND'
                WHERE job_id=:id
                """).bind("id", failedIndex).then().block(WAIT);

        post(project, TOKEN, Map.of("model", MODEL, "queryEmbedding", QUERY, "topK", 1))
                .expectStatus().isOk().expectBody()
                .jsonPath("$.data.indexStatus").isEqualTo("PARTIAL")
                .jsonPath("$.data.chunks.length()").isEqualTo(1)
                .jsonPath("$.data.chunks[0].chunkId").isEqualTo(chunk)
                .jsonPath("$.data.chunks[0].fileId").isEqualTo(Long.toString(ready))
                .jsonPath("$.data.chunks[0].text").isEqualTo("정상 RFP 원문")
                .jsonPath("$.data.failedFileIds.length()").isEqualTo(1)
                .jsonPath("$.data.failedFileIds[0]").isEqualTo(Long.toString(failed))
                .jsonPath("$.data.fileErrors.length()").isEqualTo(1)
                .jsonPath("$.data.fileErrors[0].fileId").isEqualTo(Long.toString(failed))
                .jsonPath("$.data.fileErrors[0].errorCode").isEqualTo("EMBEDDING_ARTIFACT_NOT_FOUND");

        post(project, TOKEN, Map.of("model", MODEL, "queryEmbedding", QUERY, "fileIds", List.of(ready)))
                .expectStatus().isOk().expectBody()
                .jsonPath("$.data.indexStatus").isEqualTo("READY")
                .jsonPath("$.data.failedFileIds").isEmpty()
                .jsonPath("$.data.fileErrors").isEmpty();
        post(project, TOKEN, Map.of("model", MODEL, "queryEmbedding", QUERY, "fileIds", List.of(failed)))
                .expectStatus().isOk().expectBody()
                .jsonPath("$.data.indexStatus").isEqualTo("FAILED")
                .jsonPath("$.data.chunks").isEmpty()
                .jsonPath("$.data.fileErrors[0].errorCode").isEqualTo("EMBEDDING_ARTIFACT_NOT_FOUND");
    }

    @Test
    @DisplayName("파일별 파싱·임베딩 실패 코드를 실제 파일 ID 순서대로 반환한다")
    void reportsFailureCodesFromParsingAndEmbedding() {
        long parseFailed = uploadedFile(project);
        db.sql("""
                INSERT INTO project_file_parsing_jobs(file_id,status,error_code)
                VALUES (:id,'FAILED','UNSUPPORTED_DOCUMENT')
                """).bind("id", parseFailed).then().block(WAIT);
        long embedFailed = uploadedFile(project);
        db.sql("INSERT INTO project_file_parsing_jobs(file_id,status) VALUES (:id,'SUCCEEDED')")
                .bind("id", embedFailed).then().block(WAIT);
        db.sql("""
                INSERT INTO project_file_embedding_jobs(file_id,status,error_code)
                VALUES (:id,'FAILED','EMBEDDING_FAILED')
                """).bind("id", embedFailed).then().block(WAIT);

        post(project, TOKEN, Map.of("model", MODEL, "queryEmbedding", QUERY)).expectStatus().isOk().expectBody()
                .jsonPath("$.data.indexStatus").isEqualTo("FAILED")
                .jsonPath("$.data.chunks").isEmpty()
                .jsonPath("$.data.failedFileIds[0]").isEqualTo(Long.toString(parseFailed))
                .jsonPath("$.data.fileErrors[0].fileId").isEqualTo(Long.toString(parseFailed))
                .jsonPath("$.data.fileErrors[0].errorCode").isEqualTo("UNSUPPORTED_DOCUMENT")
                .jsonPath("$.data.failedFileIds[1]").isEqualTo(Long.toString(embedFailed))
                .jsonPath("$.data.fileErrors[1].fileId").isEqualTo(Long.toString(embedFailed))
                .jsonPath("$.data.fileErrors[1].errorCode").isEqualTo("EMBEDDING_FAILED");
    }

    @Test
    @DisplayName("다른 프로젝트의 파일, 취소한 파일 및 삭제한 프로젝트는 조회할 수 없다")
    void deniesWrongOrDeletedScope() {
        long otherFile = uploadedFile(another);
        long ownFile = uploadedFile(project);
        db.sql("UPDATE project_files SET deleted_at=CURRENT_TIMESTAMP WHERE id=:id")
                .bind("id", ownFile).then().block(WAIT);
        for (long file : List.of(otherFile, ownFile)) {
            post(project, TOKEN, Map.of("model", MODEL, "queryEmbedding", QUERY, "fileIds", List.of(file)))
                    .expectStatus().isNotFound();
        }

        db.sql("UPDATE projects SET deleted_at=CURRENT_TIMESTAMP WHERE id=:id")
                .bind("id", project).then().block(WAIT);
        post(project, TOKEN, Map.of("model", MODEL, "queryEmbedding", QUERY)).expectStatus().isNotFound();
    }

    @Test
    @DisplayName("검색은 일치하는 초안 작업 또는 진행 중인 세션과 제출 목록으로 제한한다")
    void requiresMatchingJobOrActiveSession() {
        long target = uploadedFile(project);
        insertChunk(indexedJob(target, MODEL), 0, QUERY, "제출한 문서");
        long unsubmitted = createUploadedFile(project);
        insertChunk(indexedJob(unsubmitted, MODEL), 0, QUERY, "제출하지 않은 문서");
        long otherSession = createSession(another, "IN_PROGRESS");
        long activeSession = createSession(project, "IN_PROGRESS");
        long endedSession = createSession(project, "ENDED");

        postScoped(project, TOKEN, Map.of("model", MODEL, "queryEmbedding", QUERY))
                .expectStatus().isBadRequest();
        postScoped(project, TOKEN, Map.of("model", MODEL, "queryEmbedding", QUERY,
                "jobId", draftJob, "sessionId", activeSession)).expectStatus().isBadRequest();
        postScoped(project, TOKEN, Map.of("model", MODEL, "queryEmbedding", QUERY, "jobId", otherDraftJob))
                .expectStatus().isNotFound();
        for (long sessionId : List.of(endedSession, otherSession)) {
            postScoped(project, TOKEN, Map.of("model", MODEL, "queryEmbedding", QUERY, "sessionId", sessionId))
                    .expectStatus().isNotFound();
        }
        post(project, TOKEN, Map.of("model", MODEL, "queryEmbedding", QUERY, "fileIds", List.of(unsubmitted)))
                .expectStatus().isNotFound();
        postScoped(project, TOKEN, Map.of("model", MODEL, "queryEmbedding", QUERY,
                "sessionId", Long.toString(activeSession)))
                .expectStatus().isOk().expectBody().jsonPath("$.data.indexStatus").isEqualTo("READY")
                .jsonPath("$.data.chunks.length()").isEqualTo(1)
                .jsonPath("$.data.chunks[0].fileId").isEqualTo(Long.toString(target));
    }

    @Test
    @DisplayName("평가 중인 세션의 전송을 선점한 활성 작업만 제출 문서를 검색할 수 있다")
    void searchesSubmittedChunksWhileSessionIsEvaluating() {
        long target = uploadedFile(project);
        String chunk = insertChunk(indexedJob(target, MODEL), 0, QUERY, "사실 확인에 쓸 제출 문서");
        long unsubmitted = createUploadedFile(project);
        insertChunk(indexedJob(unsubmitted, MODEL), 0, QUERY, "제출하지 않은 문서");
        long evaluating = createSession(project, "EVALUATING");
        long otherEvaluating = createSession(another, "EVALUATING");
        var request = Map.<String, Object>of("model", MODEL, "queryEmbedding", QUERY, "sessionId", evaluating);

        postScoped(project, TOKEN, request).expectStatus().isNotFound();
        db.sql("INSERT INTO evaluation_jobs (session_id) VALUES (:id), (:other)")
                .bind("id", evaluating).bind("other", otherEvaluating).then().block(WAIT);
        postScoped(project, TOKEN, request).expectStatus().isNotFound();
        db.sql("UPDATE evaluation_jobs SET dispatch_attempts=1 WHERE session_id IN (:id,:other)")
                .bind("id", evaluating).bind("other", otherEvaluating).then().block(WAIT);

        // AI는 접수 응답 전에 실행을 시작할 수 있다. 선점 이후에는 PENDING과 DISPATCHED 모두 허용한다.
        for (String status : List.of("PENDING", "DISPATCHED")) {
            db.sql("UPDATE evaluation_jobs SET status=CAST(:status AS evaluation_job_status) WHERE session_id=:id")
                    .bind("id", evaluating).bind("status", status).then().block(WAIT);
            postScoped(project, TOKEN, request).expectStatus().isOk().expectBody()
                    .jsonPath("$.data.indexStatus").isEqualTo("READY")
                    .jsonPath("$.data.chunks.length()").isEqualTo(1)
                    .jsonPath("$.data.chunks[0].chunkId").isEqualTo(chunk)
                    .jsonPath("$.data.chunks[0].fileId").isEqualTo(Long.toString(target))
                    .jsonPath("$.data.chunks[0].text").isEqualTo("사실 확인에 쓸 제출 문서");
        }

        var restricted = new LinkedHashMap<>(request);
        restricted.put("fileIds", List.of(unsubmitted));
        postScoped(project, TOKEN, restricted).expectStatus().isNotFound();
        restricted.remove("fileIds");
        restricted.put("sessionId", otherEvaluating);
        postScoped(project, TOKEN, restricted).expectStatus().isNotFound();

        db.sql("UPDATE evaluation_jobs SET status='SUCCEEDED', completed_at=now() WHERE session_id=:id")
                .bind("id", evaluating).then().block(WAIT);
        postScoped(project, TOKEN, request).expectStatus().isNotFound();
        db.sql("UPDATE sessions SET status='EVALUATED' WHERE id=:id")
                .bind("id", evaluating).then().block(WAIT);
        postScoped(project, TOKEN, request).expectStatus().isNotFound();
    }

    @Test
    @DisplayName("접수 전후의 현재 위원 생성 시도에서 제출한 두 RFP의 실제 파일 출처를 찾는다")
    void searchesSubmittedEvidenceForCurrentPersonaAttempt() {
        long first = uploadedFile(project);
        long second = uploadedFile(project);
        insertChunk(indexedJob(first, MODEL), 0, QUERY, "첫 제안요청서 원문");
        insertChunk(indexedJob(second, MODEL), 0, QUERY, "둘째 제안요청서 원문");
        long unsubmitted = createUploadedFile(project);
        insertChunk(indexedJob(unsubmitted, MODEL), 0, QUERY, "제출하지 않은 문서");
        UUID job = personaJob(project, 2, 1);
        var request = Map.<String, Object>of("model", MODEL, "queryEmbedding", QUERY, "jobId", job, "attemptNo", 2);

        postScoped(project, TOKEN, request).expectStatus().isOk().expectBody()
                .jsonPath("$.data.indexStatus").isEqualTo("READY")
                .jsonPath("$.data.chunks.length()").isEqualTo(2)
                .jsonPath("$.data.chunks[0].fileId").isEqualTo(Long.toString(first))
                .jsonPath("$.data.chunks[0].sourceRefs[0].loc.page").isEqualTo(12)
                .jsonPath("$.data.chunks[1].fileId").isEqualTo(Long.toString(second));

        db.sql("UPDATE persona_generation_jobs SET status='DISPATCHED' WHERE persona_generation_job_id=:id")
                .bind("id", job).then().block(WAIT);
        var restricted = new LinkedHashMap<>(request);
        restricted.put("fileIds", List.of(second));
        postScoped(project, TOKEN, restricted).expectStatus().isOk().expectBody()
                .jsonPath("$.data.chunks.length()").isEqualTo(1)
                .jsonPath("$.data.chunks[0].fileId").isEqualTo(Long.toString(second))
                .jsonPath("$.data.chunks[0].text").isEqualTo("둘째 제안요청서 원문");
        restricted.put("fileIds", List.of(unsubmitted));
        postScoped(project, TOKEN, restricted).expectStatus().isNotFound();
    }

    @Test
    @DisplayName("인용 대조는 유사도 상위 30개 밖의 동일 문구도 다음 페이지에서 반환한다")
    void scansAllSubmittedChunksForCitation() {
        long first = uploadedFile(project);
        long second = uploadedFile(project);
        UUID firstIndex = indexedJob(first, MODEL);
        for (int index = 0; index < 30; index++) {
            insertChunk(firstIndex, index, QUERY, index == 0 ? "공통 문구" : "문구 " + index);
        }
        insertChunk(indexedJob(second, MODEL), 0, vector(0, 1), "공통 문구");
        UUID job = personaJob(project, 2, 1);
        var search = Map.<String, Object>of("jobId", job, "attemptNo", 2, "fileIds", List.of(first, second),
                "model", MODEL, "queryEmbedding", QUERY, "topK", 30);
        postScoped(project, TOKEN, search).expectStatus().isOk().expectBody()
                .jsonPath("$.data.chunks.length()").isEqualTo(30)
                .jsonPath("$.data.chunks[29].fileId").isEqualTo(Long.toString(first))
                .jsonPath("$.data.nextChunkId").doesNotExist();

        String cursor = db.sql("""
                SELECT CAST(id AS text) FROM project_file_chunks WHERE embedding_job_id=:id AND chunk_order=29
                """).bind("id", firstIndex).mapValue(String.class).one().block(WAIT);
        var scan = new LinkedHashMap<String, Object>(Map.of(
                "jobId", job, "attemptNo", 2, "fileIds", List.of(first, second), "afterChunkId", "0"));
        postScoped(project, TOKEN, scan).expectStatus().isOk().expectBody()
                .jsonPath("$.data.indexStatus").isEqualTo("READY")
                .jsonPath("$.data.chunks.length()").isEqualTo(30)
                .jsonPath("$.data.chunks[0].text").isEqualTo("공통 문구")
                .jsonPath("$.data.chunks[0].score").doesNotExist()
                .jsonPath("$.data.chunks[29].chunkOrder").isEqualTo(29)
                .jsonPath("$.data.nextChunkId").isEqualTo(cursor);

        scan.put("afterChunkId", cursor);
        postScoped(project, TOKEN, scan).expectStatus().isOk().expectBody()
                .jsonPath("$.data.chunks.length()").isEqualTo(1)
                .jsonPath("$.data.chunks[0].fileId").isEqualTo(Long.toString(second))
                .jsonPath("$.data.chunks[0].text").isEqualTo("공통 문구")
                .jsonPath("$.data.nextChunkId").doesNotExist();

        scan.put("attemptNo", 1);
        postScoped(project, TOKEN, scan).expectStatus().isNotFound();
        scan.remove("attemptNo");
        postScoped(project, TOKEN, scan).expectStatus().isBadRequest();
    }

    @Test
    @DisplayName("다른 프로젝트·이전 시도·미전송·종료된 위원 생성 작업에는 근거를 반환하지 않는다")
    void rejectsInactiveOrForeignPersonaAttempt() {
        long file = uploadedFile(project);
        insertChunk(indexedJob(file, MODEL), 0, QUERY, "같은 프로젝트 근거");
        UUID current = personaJob(project, 2, 1);
        UUID unclaimed = personaJob(project, 1, 0);
        UUID other = personaJob(another, 2, 1);
        var request = new LinkedHashMap<String, Object>(Map.of("model", MODEL, "queryEmbedding", QUERY));
        request.put("jobId", current);
        postScoped(project, TOKEN, request).expectStatus().isNotFound();
        request.put("attemptNo", 1);
        postScoped(project, TOKEN, request).expectStatus().isNotFound();
        request.put("jobId", unclaimed);
        postScoped(project, TOKEN, request).expectStatus().isNotFound();
        request.put("jobId", other);
        request.put("attemptNo", 2);
        postScoped(project, TOKEN, request).expectStatus().isNotFound();
        db.sql("""
                UPDATE persona_generation_jobs SET status='SUCCEEDED', completed_at=CURRENT_TIMESTAMP
                WHERE persona_generation_job_id=:id
                """).bind("id", current).then().block(WAIT);
        request.put("jobId", current);
        postScoped(project, TOKEN, request).expectStatus().isNotFound();
    }

    @Test
    @DisplayName("소수·0 시도 번호와 회차 검색에 붙인 시도 번호는 400이다")
    void requiresPositiveIntegralAttemptOnJobOnly() {
        UUID job = personaJob(project, 1, 1);
        for (Number attempt : List.of(0, 1.9)) {
            postScoped(project, TOKEN, Map.of("model", MODEL, "queryEmbedding", QUERY,
                    "jobId", job, "attemptNo", attempt)).expectStatus().isBadRequest();
        }
        postScoped(project, TOKEN, Map.of("model", MODEL, "queryEmbedding", QUERY,
                "sessionId", createSession(project, "IN_PROGRESS"), "attemptNo", 1)).expectStatus().isBadRequest();
    }

    @Test
    @DisplayName("벡터 크기가 float 최댓값 또는 최솟값이어도 같은 근거를 1위로 반환한다")
    void normalizesExtremeQueryMagnitudes() {
        var job = indexedJob(uploadedFile(project), MODEL);
        String match = insertChunk(job, 0, QUERY, "일치");
        insertChunk(job, 1, vector(0, 1), "다른 방향");
        for (float value : new float[]{Float.MAX_VALUE, Float.MIN_VALUE}) {
            post(project, TOKEN, Map.of("model", MODEL, "queryEmbedding", vector(value, 0), "topK", 1))
                    .expectStatus().isOk().expectBody().jsonPath("$.data.chunks[0].chunkId").isEqualTo(match)
                    .jsonPath("$.data.chunks[0].score").isEqualTo(1.0);
        }
    }

    @Test
    @DisplayName("이미 적재한 청크가 있어도 파일 파싱 실패가 확인되면 원문을 반환하지 않는다")
    void hidesChunksWhenPipelineFailed() {
        long fileId = uploadedFile(project);
        var job = indexedJob(fileId, MODEL);
        insertChunk(job, 0, QUERY, "반환하지 않을 문장");
        db.sql("UPDATE project_file_parsing_jobs SET status='FAILED', error_code='PARSER_FAILED' WHERE file_id=:id")
                .bind("id", fileId).then().block(WAIT);
        expectState(fileId, "FAILED");
    }

    @Test
    @DisplayName("서비스 토큰 누락과 오입력은 401, 차원·영벡터·개수 제한 위반은 400이다")
    void rejectsInvalidTokenAndVector() {
        Map<String, Object> valid = Map.of("model", MODEL, "queryEmbedding", QUERY);
        post(project, null, valid).expectStatus().isUnauthorized();
        post(project, "wrong-token", valid).expectStatus().isUnauthorized();
        post(project, TOKEN, Map.of("model", MODEL, "queryEmbedding", List.of(1))).expectStatus().isBadRequest();
        post(project, TOKEN, Map.of("model", MODEL, "queryEmbedding", vector(0, 0))).expectStatus().isBadRequest();
        post(project, TOKEN, Map.of("model", MODEL, "queryEmbedding", QUERY, "topK", 31)).expectStatus().isBadRequest();
    }

    private long createProject(String title) {
        return db.sql("INSERT INTO projects(user_id,title,status) VALUES (:owner,:title,'PROCESSING') RETURNING id")
                .bind("owner", owner).bind("title", title).mapValue(Long.class).one().block(WAIT);
    }

    private UUID createDraftJob(long projectId) {
        return db.sql("""
                INSERT INTO project_document_jobs (project_id,files,status,initial_draft_request)
                VALUES (:project,'[]'::jsonb,'DISPATCHED','{}'::jsonb) RETURNING job_id
                """).bind("project", projectId).mapValue(UUID.class).one().block(WAIT);
    }

    private UUID personaJob(long projectId, int attemptNo, int dispatches) {
        db.sql("UPDATE project_document_jobs SET status='SUCCEEDED' WHERE project_id=:project")
                .bind("project", projectId).then().block(WAIT);
        return db.sql("""
                WITH persona_set AS (
                    INSERT INTO persona_sets(project_id) VALUES (:project) RETURNING persona_set_id
                )
                INSERT INTO persona_generation_jobs(persona_set_id,attempt_no,dispatch_attempts)
                SELECT persona_set_id,:attempt,:dispatches FROM persona_set RETURNING persona_generation_job_id
                """).bind("project", projectId).bind("attempt", attemptNo).bind("dispatches", dispatches)
                .mapValue(UUID.class).one().block(WAIT);
    }

    private long createSession(long projectId, String status) {
        return db.sql("""
                INSERT INTO sessions (project_id,user_id,status)
                VALUES (:project,:owner,CAST(:status AS session_status)) RETURNING id
                """).bind("project", projectId).bind("owner", owner).bind("status", status)
                .mapValue(Long.class).one().block(WAIT);
    }

    private long uploadedFile(long projectId) {
        long fileId = createUploadedFile(projectId);
        db.sql("""
                UPDATE project_document_jobs
                SET files = files || jsonb_build_array(jsonb_build_object('fileId', CAST(:file AS text)))
                WHERE project_id=:project
                """).bind("file", fileId).bind("project", projectId).then().block(WAIT);
        return fileId;
    }

    private long createUploadedFile(long projectId) {
        String key = ProjectFileFixtures.insertPdf(db, projectId, "RFP", UUID.randomUUID() + ".pdf", "UPLOADED");
        return db.sql("SELECT id FROM project_files WHERE storage_key=:key")
                .bind("key", key).mapValue(Long.class).one().block(WAIT);
    }

    private UUID indexedJob(long file, String model) {
        db.sql("INSERT INTO project_file_parsing_jobs(file_id,status) VALUES (:file,'SUCCEEDED')")
                .bind("file", file).then().block(WAIT);
        return db.sql("""
                INSERT INTO project_file_embedding_jobs
                    (file_id,status,index_status,artifact_key,embedding_model,indexed_at)
                VALUES (:file,'SUCCEEDED','SUCCEEDED','test-asset',:model,CURRENT_TIMESTAMP)
                RETURNING job_id
                """).bind("file", file).bind("model", model).mapValue(UUID.class).one().block(WAIT);
    }

    private String insertChunk(UUID job, int position, List<Float> embedding, String text) {
        String key = "chunk-" + position;
        db.sql("""
                INSERT INTO project_file_chunks
                    (embedding_job_id,chunk_key,chunk_order,chunk_text,section_path,source_refs,embedding)
                VALUES (:job,:key,:position,:text,'["사업 운영"]'::jsonb,
                        '[{"elementId":"e1","loc":{"page":12},"textRange":{"start":0,"end":4}}]'::jsonb,
                        CAST(:vec AS public.vector))
                """).bind("job", job).bind("key", key).bind("position", position)
                .bind("text", text).bind("vec", embedding.toString()).then().block(WAIT);
        return key;
    }

    private void expectState(long file, String state) {
        post(project, TOKEN, Map.of("model", MODEL, "queryEmbedding", QUERY, "fileIds", List.of(file)))
                .expectStatus().isOk().expectBody().jsonPath("$.data.indexStatus").isEqualTo(state)
                .jsonPath("$.data.chunks.length()").isEqualTo(0);
    }

    private WebTestClient.ResponseSpec post(long projectId, String token, Map<String, Object> body) {
        var scoped = new LinkedHashMap<>(body);
        scoped.put("jobId", projectId == project ? draftJob : otherDraftJob);
        return postScoped(projectId, token, scoped);
    }

    private WebTestClient.ResponseSpec postScoped(long projectId, String token, Map<String, Object> body) {
        var request = TestHttp.client(port, WAIT).post().uri(URL, projectId).contentType(MediaType.APPLICATION_JSON);
        if (token != null) request.headers(headers -> headers.setBearerAuth(token));
        return request.bodyValue(body).exchange();
    }

    private static List<Float> vector(float first, float second) {
        return IntStream.range(0, 1024).mapToObj(i -> i == 0 ? first : (i == 1 ? second : 0f)).toList();
    }
}
