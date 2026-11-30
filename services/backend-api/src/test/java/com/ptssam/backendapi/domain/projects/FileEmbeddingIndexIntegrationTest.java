package com.ptssam.backendapi.domain.projects;

import com.ptssam.backendapi.domain.projects.dto.DocumentJobResult;
import com.ptssam.backendapi.domain.projects.dto.FileChunkSearchRequest;
import com.ptssam.backendapi.domain.projects.entity.DocumentJobStatus;
import com.ptssam.backendapi.domain.projects.repository.FileEmbeddingIndexRepository;
import com.ptssam.backendapi.domain.projects.repository.FileEmbeddingJobRepository;
import com.ptssam.backendapi.domain.projects.service.DocumentJobService;
import com.ptssam.backendapi.domain.projects.service.FileChunkSearchService;
import com.ptssam.backendapi.domain.projects.service.FileEmbeddingIndexer;
import com.ptssam.backendapi.global.config.S3ClientConfiguration.S3Properties;
import com.ptssam.backendapi.global.db.JobLockTimeout;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.TestPropertySource;
import org.springframework.test.context.bean.override.mockito.MockitoBean;
import org.springframework.transaction.ReactiveTransactionManager;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;
import software.amazon.awssdk.core.async.AsyncResponseTransformer;
import software.amazon.awssdk.core.async.ResponsePublisher;
import software.amazon.awssdk.core.async.SdkPublisher;
import software.amazon.awssdk.services.s3.S3AsyncClient;
import software.amazon.awssdk.services.s3.model.GetObjectRequest;
import software.amazon.awssdk.services.s3.model.GetObjectResponse;
import software.amazon.awssdk.services.s3.model.S3Exception;
import tools.jackson.databind.ObjectMapper;
import tools.jackson.databind.node.ObjectNode;

import java.nio.ByteBuffer;
import java.time.Duration;
import java.util.Collections;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;
import java.util.function.Consumer;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.argThat;
import static org.mockito.Mockito.doAnswer;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;

@SpringBootTest(properties = {"app.dev-seed.enabled=false", "aws.s3.enabled=TRUE",
        "aws.s3.region=ap-northeast-2", "aws.s3.bucket=embedding-index-test",
        "app.file-embedding.dispatch.enabled=false", "app.file-embedding.index.enabled=TRUE",
        "app.file-embedding.index.poll-delay=3600000"})
@ActiveProfiles({"local", "test"})
@TestPropertySource("classpath:application-test.properties")
@DisplayName("[문서 분석] S3 임베딩 산출물의 PostgreSQL 적재")
class FileEmbeddingIndexIntegrationTest {
    private static final Duration WAIT = Duration.ofSeconds(15);
    private static final DocumentJobResult SUCCESS = new DocumentJobResult(DocumentJobStatus.SUCCEEDED, null);
    private static final String BUCKET = "embedding-index-test";
    private static final String TEXT = "🛠 복구 목표 30분";

    @Autowired DatabaseClient db;
    @Autowired ObjectMapper mapper;
    @Autowired DocumentJobService results;
    @Autowired FileChunkSearchService search;
    @Autowired FileEmbeddingJobRepository embeddingJobs;
    @Autowired FileEmbeddingIndexRepository indexes;
    @Autowired FileEmbeddingIndexer scheduledIndexer;
    @Autowired ReactiveTransactionManager transactions;
    @Autowired JobLockTimeout lockTimeout;
    @MockitoBean S3AsyncClient scheduledS3;

    private final S3AsyncClient s3 = mock(S3AsyncClient.class);
    private FileEmbeddingIndexer indexer;
    private long owner;
    private long project;
    private long file;
    private UUID job;
    private UUID draftJob;
    private String sourceHash;

    @BeforeEach
    void createJob() {
        owner = db.sql("INSERT INTO users(email,password,name) VALUES (:email,'unused','Owner') RETURNING id")
                .bind("email", UUID.randomUUID() + "@example.invalid").mapValue(Long.class).one().block(WAIT);
        project = db.sql("INSERT INTO projects(user_id,title,status) VALUES (:id,'적재','PROCESSING') RETURNING id")
                .bind("id", owner).mapValue(Long.class).one().block(WAIT);
        String key = ProjectFileFixtures.insertPdf(db, project, "RFP", "index.pdf", "UPLOADED");
        var source = db.sql("SELECT id, content_sha256 FROM project_files WHERE storage_key=:key")
                .bind("key", key).fetch().one().block(WAIT);
        file = (Long) source.get("id");
        sourceHash = (String) source.get("content_sha256");
        db.sql("INSERT INTO project_file_parsing_jobs(file_id,status) VALUES (:id,'SUCCEEDED')")
                .bind("id", file).then().block(WAIT);
        job = db.sql("""
                INSERT INTO project_file_embedding_jobs(file_id,status,dispatch_attempts)
                VALUES (:id,'PROCESSING',1) RETURNING job_id
                """).bind("id", file).mapValue(UUID.class).one().block(WAIT);
        draftJob = db.sql("""
                INSERT INTO project_document_jobs(project_id,files)
                VALUES (:project,jsonb_build_array(jsonb_build_object('fileId',CAST(:file AS text), 'fileType','RFP')))
                RETURNING job_id
                """).bind("project", project).bind("file", file).mapValue(UUID.class).one().block(WAIT);
        indexer = new FileEmbeddingIndexer(indexes, s3, new S3Properties("ap-northeast-2", BUCKET, null),
                mapper, transactions, lockTimeout);
    }

    @AfterEach
    void removeFixture() {
        db.sql("DELETE FROM project_document_jobs WHERE project_id=:id").bind("id", project).then()
                .then(db.sql("DELETE FROM project_file_parsing_jobs WHERE file_id=:id").bind("id", file).then())
                .then(db.sql("DELETE FROM project_files WHERE project_id=:id").bind("id", project).then())
                .then(db.sql("DELETE FROM projects WHERE id=:id").bind("id", project).then())
                .then(db.sql("DELETE FROM users WHERE id=:id").bind("id", owner).then()).block(WAIT);
    }

    @Test
    @DisplayName("임베딩 콜백 재전송과 두 적재 워커가 경합해도 청크별 벡터와 인용 근거를 한 번 저장한다")
    void indexesOneCopy() {
        Mono.when(results.applyFileEmbeddingResult(job, SUCCESS), results.applyFileEmbeddingResult(job, SUCCESS)).block(WAIT);
        assertThat(indexState()).containsEntry("status", "SUCCEEDED").containsEntry("index_status", "PENDING")
                .containsEntry("artifact_key", artifactKey());
        verifyNoInteractions(s3);
        assertThat(results.claimInitialDrafts(2, 4, WAIT, WAIT).block(WAIT)).isEmpty();
        serve(artifact(2));

        Mono.when(indexer.indexDueJobs(), indexer.indexDueJobs()).block(WAIT);
        assertThat(indexState()).containsEntry("index_status", "SUCCEEDED").containsEntry("index_attempts", 1)
                .containsEntry("embedding_model", "BAAI/bge-m3");
        assertThat(db.sql("""
                SELECT chunk_order, chunk_key, chunk_text, public.vector_dims(embedding) AS dimensions,
                       section_path->>0 AS section, source_refs->0->'loc'->>'page' AS page,
                       source_refs->0->'textRange'->>'end' AS quote_end
                FROM project_file_chunks WHERE embedding_job_id=:id ORDER BY chunk_order
                """).bind("id", job).fetch().all().collectList().block(WAIT))
                .hasSize(2).first().satisfies(row -> assertThat(row)
                        .containsEntry("chunk_order", 0).containsEntry("chunk_key", file + ":e0#0")
                        .containsEntry("chunk_text", TEXT).containsEntry("dimensions", 1024)
                        .containsEntry("section", "복구").containsEntry("page", "1")
                        .containsEntry("quote_end", Integer.toString(TEXT.codePointCount(0, TEXT.length()))));
        assertThat(results.claimInitialDrafts(2, 4, WAIT, WAIT).block(WAIT))
                .singleElement().satisfies(claim -> assertThat(claim.claim().jobId()).isEqualTo(draftJob));
        var evidence = search.search(project, new FileChunkSearchRequest(draftJob, null, null, "BAAI/bge-m3",
                Collections.nCopies(1024, 0.25f), 1, List.of(file), null)).block(WAIT);
        assertThat(evidence.chunks().get(0).path("chunkId").asString()).isEqualTo(file + ":e0#0");
        assertThat(evidence.chunks().get(0).path("text").asString()).isEqualTo(TEXT);
        assertThat(evidence.chunks().get(0).path("sourceRefs").get(0).path("loc").path("page").asInt()).isEqualTo(1);
        verify(s3).getObject(argThat((GetObjectRequest request) ->
                        BUCKET.equals(request.bucket()) && artifactKey().equals(request.key())),
                org.mockito.ArgumentMatchers.<AsyncResponseTransformer<GetObjectResponse, ResponsePublisher<GetObjectResponse>>>any());
    }

    @Test
    @DisplayName("콜백 유실 후 상태 조회로 임베딩 성공을 확정해도 같은 키로 적재 대기를 등록한다")
    void queuesRecoveredSuccess() {
        var lookup = embeddingJobs.claimResultLookups(1, 4, Duration.ofSeconds(20)).single().block(WAIT);
        assertThat(lookup.claim().jobId()).isEqualTo(job);
        results.applyFileEmbeddingResult(lookup, SUCCESS).block(WAIT);
        assertThat(indexState()).containsEntry("index_status", "PENDING").containsEntry("artifact_key", artifactKey());
        serve(artifact(1));
        indexer.indexDueJobs().block(WAIT);
        assertThat(chunkCount()).isEqualTo(1);
    }

    @Test
    @DisplayName("S3 산출물이 일시적으로 없으면 임베딩 성공을 유지하고 이후 적재만 재시도한다")
    void retriesMissingObject() {
        completeEmbedding();
        var missing = S3Exception.builder().statusCode(404).build();
        byte[] bytes = artifact(1);
        serveFuture(CompletableFuture.failedFuture(missing), response(bytes));
        indexer.indexDueJobs().block(WAIT);

        assertThat(indexState()).containsEntry("status", "SUCCEEDED").containsEntry("index_status", "PENDING")
                .containsEntry("index_attempts", 1);
        assertThat(chunkCount()).isZero();
        indexer.indexDueJobs().block(WAIT);
        assertThat(indexState()).containsEntry("index_attempts", 1);

        makeDue();
        indexer.indexDueJobs().block(WAIT);
        assertThat(indexState()).containsEntry("index_status", "SUCCEEDED").containsEntry("index_attempts", 2);
        assertThat(chunkCount()).isEqualTo(1);
    }

    @Test
    @DisplayName("첫 적재와 재시도 세 번 동안 S3 결과가 없으면 적재만 실패로 기록한다")
    void stopsRetryingMissingObject() {
        completeEmbedding();
        var missing = S3Exception.builder().statusCode(404).build();
        var failed = CompletableFuture.<ResponsePublisher<GetObjectResponse>>failedFuture(missing);
        serveFuture(failed, failed);
        for (int i = 0; i < 4; i++) {
            makeDue();
            indexer.indexDueJobs().block(WAIT);
        }

        assertThat(indexState()).containsEntry("status", "SUCCEEDED").containsEntry("index_status", "FAILED")
                .containsEntry("index_attempts", 4).containsEntry("index_error_code", "EMBEDDING_ARTIFACT_NOT_FOUND");
        assertThat(chunkCount()).isZero();
        assertThat(results.claimInitialDrafts(2, 4, WAIT, WAIT).block(WAIT)).isEmpty();
        assertThat(db.sql("""
                SELECT j.status AS draft_status, j.error_code, p.status::text AS project_status
                FROM project_document_jobs j JOIN projects p ON p.id=j.project_id WHERE j.job_id=:id
                """).bind("id", draftJob).fetch().one().block(WAIT))
                .containsEntry("draft_status", "FAILED").containsEntry("error_code", "DOCUMENT_INDEX_FAILED")
                .containsEntry("project_status", "FAILED");
        indexer.indexDueJobs().block(WAIT);
        verify(s3, times(4)).getObject(any(GetObjectRequest.class),
                org.mockito.ArgumentMatchers.<AsyncResponseTransformer<GetObjectResponse, ResponsePublisher<GetObjectResponse>>>any());
    }

    @Test
    @DisplayName("파일 ID가 다른 산출물은 청크를 저장하지 않고 적재 실패로 기록한다")
    void rejectsOtherFile() {
        completeEmbedding();
        var invalid = artifactNode(1).put("fileId", Long.toString(file + 1));
        serve(mapper.writeValueAsBytes(invalid));
        indexer.indexDueJobs().block(WAIT);

        assertThat(indexState()).containsEntry("status", "SUCCEEDED").containsEntry("index_status", "FAILED")
                .containsEntry("index_error_code", "INVALID_EMBEDDING_ARTIFACT").containsEntry("index_attempts", 1);
        assertThat(chunkCount()).isZero();
    }

    @Test
    @DisplayName("두 번째 저장 배치가 실패하면 첫 배치와 성공 표시도 롤백되고 재시도에서 전부 저장된다")
    void rollsBackPartialInsert() {
        completeEmbedding();
        serve(artifact(65));
        db.sql("""
                ALTER TABLE project_file_chunks ADD CONSTRAINT reject_index_test_batch CHECK (chunk_order <> 64)
                """).then().block(WAIT);
        try {
            indexer.indexDueJobs().block(WAIT);
            assertThat(chunkCount()).isZero();
            assertThat(indexState()).containsEntry("index_status", "PENDING").containsEntry("index_attempts", 1);
        } finally {
            db.sql("ALTER TABLE project_file_chunks DROP CONSTRAINT reject_index_test_batch").then().block(WAIT);
        }

        makeDue();
        indexer.indexDueJobs().block(WAIT);
        assertThat(chunkCount()).isEqualTo(65);
        assertThat(indexState()).containsEntry("index_status", "SUCCEEDED");
    }

    @Test
    @DisplayName("휴지통에 있는 프로젝트의 산출물은 복구할 때까지 다운로드하지 않는다")
    void skipsTrashedProject() {
        completeEmbedding();
        db.sql("UPDATE projects SET deleted_at=CURRENT_TIMESTAMP WHERE id=:id").bind("id", project).then().block(WAIT);
        indexer.indexDueJobs().block(WAIT);
        verifyNoInteractions(s3);

        db.sql("UPDATE projects SET deleted_at=NULL WHERE id=:id").bind("id", project).then().block(WAIT);
        serve(artifact(1));
        indexer.indexDueJobs().block(WAIT);
        assertThat(chunkCount()).isEqualTo(1);
    }

    @Test
    @DisplayName("과거 임베딩 성공 행도 두 워커가 경합하면 한 번만 이관하고 위원 초안 전송을 허용한다")
    void backfillsExistingSuccess() {
        assertThat(scheduledIndexer).isNotNull();
        markPreviouslySucceeded();
        assertThat(results.claimInitialDrafts(2, 4, WAIT, WAIT).block(WAIT)).isEmpty();
        serve(artifact(1));

        Mono.when(indexer.indexDueJobs(), indexer.indexDueJobs()).block(WAIT);

        assertThat(indexState()).containsEntry("status", "SUCCEEDED").containsEntry("index_status", "SUCCEEDED")
                .containsEntry("artifact_key", artifactKey()).containsEntry("index_attempts", 1);
        assertThat(chunkCount()).isEqualTo(1);
        assertThat(results.claimInitialDrafts(2, 4, WAIT, WAIT).block(WAIT))
                .singleElement().satisfies(claim -> assertThat(claim.claim().jobId()).isEqualTo(draftJob));
        verify(s3).getObject(any(GetObjectRequest.class),
                org.mockito.ArgumentMatchers.<AsyncResponseTransformer<GetObjectResponse, ResponsePublisher<GetObjectResponse>>>any());
    }

    @Test
    @DisplayName("버전 경로의 미적재 성공 건은 같은 파일 경로에서 벡터를 읽어 백필한다")
    void backfillsVersionedArtifact() {
        String root = "dev/2026.11.25/projects/%d/files/%d/%s".formatted(project, file, UUID.randomUUID());
        String expectedKey = root + "/file-jobs/v1/embeddings/" + job + ".json";
        db.sql("UPDATE project_files SET storage_key=:key WHERE id=:id")
                .bind("key", root + "/source.pdf").bind("id", file).then().block(WAIT);
        markPreviouslySucceeded();
        serve(artifact(1));

        indexer.indexDueJobs().block(WAIT);

        assertThat(indexState()).containsEntry("index_status", "SUCCEEDED")
                .containsEntry("artifact_key", expectedKey);
        assertThat(chunkCount()).isEqualTo(1);
        verify(s3).getObject(argThat((GetObjectRequest request) -> expectedKey.equals(request.key())),
                org.mockito.ArgumentMatchers.<AsyncResponseTransformer<GetObjectResponse, ResponsePublisher<GetObjectResponse>>>any());
    }

    @Test
    @DisplayName("기존 구형 산출물은 파싱 원문과 대조해 생성 설명을 빼고 원문·좌표·벡터를 적재한다")
    void restoresLegacyCitationsWithoutReembedding() {
        markPreviouslySucceeded();
        serveLegacy(sourceHash, "복구 흐름");

        indexer.indexDueJobs().block(WAIT);

        assertThat(indexState()).containsEntry("index_status", "SUCCEEDED").containsEntry("index_attempts", 1);
        assertThat(db.sql("""
                SELECT chunk_key, chunk_text, source_refs->0->'loc'->>'page' AS page,
                       source_refs->0->>'asset' AS asset, source_refs->0->'textRange'->>'end' AS quote_end,
                       public.vector_dims(embedding) AS dimensions
                FROM project_file_chunks WHERE embedding_job_id=:id
                """).bind("id", job).fetch().all().collectList().block(WAIT)).singleElement()
                .satisfies(row -> assertThat(row).containsEntry("chunk_key", file + ":e0#0")
                        .containsEntry("chunk_text", TEXT).containsEntry("page", "12")
                        .containsEntry("asset", "assets/figure.png").containsEntry("dimensions", 1024)
                        .containsEntry("quote_end", Integer.toString(TEXT.codePointCount(0, TEXT.length()))));
    }

    @Test
    @DisplayName("구형 산출물과 파싱 원본의 해시가 다르면 원문을 저장하지 않고 적재 실패를 기록한다")
    void rejectsLegacyArtifactWithDifferentSource() {
        markPreviouslySucceeded();
        serveLegacy("f".repeat(64), "복구 흐름");

        indexer.indexDueJobs().block(WAIT);

        assertThat(indexState()).containsEntry("status", "SUCCEEDED").containsEntry("index_status", "FAILED")
                .containsEntry("index_error_code", "LEGACY_EMBEDDING_SOURCE_MISMATCH");
        assertThat(chunkCount()).isZero();
    }

    @Test
    @DisplayName("비전 분석 버전의 기존 벡터를 복구하고 그림 해석과 반복 표 헤더는 원문에서 제외한다")
    void restoresLegacyVisionArtifacts() {
        markPreviouslySucceeded();
        var legacy = artifactNode(3);
        legacy.remove("schema");
        var parsed = mapper.createObjectNode().put("schema", "ptssam.parse/v1");
        parsed.putObject("source").put("sha256", sourceHash);
        var elements = parsed.putArray("elements");
        var figure = elements.addObject().put("id", "e0").put("type", "figure").put("text", TEXT);
        figure.putObject("loc").put("page", 12);
        var data = figure.putObject("figure").put("asset", "assets/diagram.png").putObject("analysis")
                .put("title", "배치도").putObject("data");
        data.putArray("key_values").addObject().put("key", "좌석").put("value", "37");
        var viewTable = data.putObject("table");
        viewTable.putArray("header").add("항목").add("값");
        viewTable.putArray("rows").addArray().add("길이").add("130");
        configureLegacyChunk((ObjectNode) legacy.path("chunks").get(0), figure, 0,
                "배치도\n" + TEXT + "\n[그림에서 읽은 값]\n좌석: 37\n항목 | 값\n길이 | 130");

        String header = "| 항목 | 값 |\n|---|---|";
        String first = "| 첫 행 | " + "🛠".repeat(1100) + " |";
        String second = "| 둘째 행 | " + "가".repeat(1100) + " |";
        var table = elements.addObject().put("id", "e1").put("type", "table")
                .put("text", header + "\n" + first + "\n" + second);
        table.putObject("loc").put("page", 13).putArray("bbox").add(1.5).add(2).add(30).add(40);
        configureLegacyChunk((ObjectNode) legacy.path("chunks").get(1), table, 0, header + "\n" + first);
        configureLegacyChunk((ObjectNode) legacy.path("chunks").get(2), table, 1, header + "\n" + second);
        serveLegacyArtifacts(legacy, parsed);

        indexer.indexDueJobs().block(WAIT);

        assertThat(indexState()).containsEntry("index_status", "SUCCEEDED");
        assertThat(db.sql("""
                SELECT chunk_text FROM project_file_chunks WHERE embedding_job_id=:id ORDER BY chunk_order
                """).bind("id", job).mapValue(String.class).all().collectList().block(WAIT))
                .containsExactly(TEXT, header + "\n" + first, second);
    }

    @ParameterizedTest(name = "{0} 불일치")
    @ValueSource(strings = {"페이지", "좌표", "이미지", "섹션"})
    @DisplayName("문구와 파일 해시가 같아도 구형 산출물의 출처가 어긋나면 적재하지 않는다")
    void rejectsLegacyArtifactWithDifferentProvenance(String field) {
        markPreviouslySucceeded();
        serveLegacy(sourceHash, "복구 흐름", element -> {
            switch (field) {
                case "페이지" -> ((ObjectNode) element.get("loc")).put("page", 9);
                case "좌표" -> ((ObjectNode) element.get("loc")).putArray("bbox").add(9).add(44).add(100).add(92);
                case "이미지" -> ((ObjectNode) element.get("figure")).put("asset", "assets/another.png");
                case "섹션" -> element.putArray("section_path").add("다른 섹션");
                default -> throw new IllegalArgumentException(field);
            }
        });

        indexer.indexDueJobs().block(WAIT);

        assertThat(indexState()).containsEntry("status", "SUCCEEDED").containsEntry("index_status", "FAILED")
                .containsEntry("index_error_code", "LEGACY_EMBEDDING_SOURCE_MISMATCH");
        assertThat(chunkCount()).isZero();
    }

    @Test
    @DisplayName("제출 목록에 없는 구형 파일은 이관 대상이 아니다")
    void skipsUnsubmittedLegacyFile() {
        markPreviouslySucceeded();
        db.sql("DELETE FROM project_document_jobs WHERE job_id=:id").bind("id", draftJob).then().block(WAIT);

        indexer.indexDueJobs().block(WAIT);

        verifyNoInteractions(s3);
        assertThat(indexState().get("index_status")).isNull();
    }

    @Test
    @DisplayName("v3 산출물: part 파일을 차례로 읽어 청크 순서를 이어 붙이고 base64 벡터를 복원한다")
    void indexesPartedManifest() {
        completeEmbedding();
        serveByKey(Map.of(artifactKey(), manifest(List.of(partKey(0), partKey(1)), List.of(2, 1), 3),
                partKey(0), partBody(0, 2), partKey(1), partBody(2, 1)));

        indexer.indexDueJobs().block(WAIT);

        assertThat(indexState()).containsEntry("index_status", "SUCCEEDED").containsEntry("embedding_model", "BAAI/bge-m3");
        assertThat(db.sql("""
                SELECT chunk_order, chunk_key, public.vector_dims(embedding) AS dimensions,
                       CAST(embedding AS text) LIKE '[0.25,%' AS restored
                FROM project_file_chunks WHERE embedding_job_id=:id ORDER BY chunk_order
                """).bind("id", job).fetch().all().collectList().block(WAIT))
                .extracting(row -> row.get("chunk_order") + ":" + row.get("chunk_key") + ":" + row.get("dimensions") + ":" + row.get("restored"))
                .containsExactly("0:" + file + ":e0#0:1024:true", "1:" + file + ":e1#0:1024:true", "2:" + file + ":e2#0:1024:true");
    }

    @Test
    @DisplayName("v3 산출물: 다른 파일 경로의 part 나 개수가 맞지 않는 manifest 는 재시도 없이 실패한다")
    void rejectsUnsafeManifest() {
        completeEmbedding();
        String foreign = "projects/999/files/1/file-jobs/v1/embeddings/x/part-0000.json";
        serveByKey(Map.of(artifactKey(), manifest(List.of(foreign), List.of(1), 1), foreign, partBody(0, 1)));
        indexer.indexDueJobs().block(WAIT);
        assertThat(indexState()).containsEntry("index_status", "FAILED")
                .containsEntry("index_error_code", "INVALID_EMBEDDING_ARTIFACT");
        assertThat(chunkCount()).isZero();
    }

    @Test
    @DisplayName("v3 산출물: 뒤 part 가 잘못되면 앞 part 에서 넣은 청크와 성공 표시를 모두 되돌린다")
    void rollsBackWhenLaterPartInvalid() {
        completeEmbedding();
        serveByKey(Map.of(artifactKey(), manifest(List.of(partKey(0), partKey(1)), List.of(2, 2), 4),
                partKey(0), partBody(0, 2), partKey(1), partBody(2, 1)));
        indexer.indexDueJobs().block(WAIT);
        assertThat(indexState()).containsEntry("index_status", "FAILED")
                .containsEntry("index_error_code", "INVALID_EMBEDDING_ARTIFACT");
        assertThat(chunkCount()).isZero();
    }

    private String partKey(int number) {
        return "projects/%d/files/%d/file-jobs/v1/embeddings/%s/part-%04d.json".formatted(project, file, job, number);
    }

    private byte[] manifest(List<String> keys, List<Integer> counts, int total) {
        var body = mapper.createObjectNode().put("schema", "ptssam.embedding/v3")
                .put("projectId", Long.toString(project)).put("fileId", Long.toString(file))
                .put("sourceSha256", sourceHash).put("model", "BAAI/bge-m3").put("dimensions", 1024)
                .put("vectorEncoding", "f32le-base64").put("chunkCount", total);
        var parts = body.putArray("parts");
        for (int i = 0; i < keys.size(); i++) parts.addObject().put("key", keys.get(i)).put("count", counts.get(i));
        return mapper.writeValueAsBytes(body);
    }

    private byte[] partBody(int first, int count) {
        var buffer = java.nio.ByteBuffer.allocate(1024 * Float.BYTES).order(java.nio.ByteOrder.LITTLE_ENDIAN);
        for (int j = 0; j < 1024; j++) buffer.putFloat(0.25f);
        String vector = java.util.Base64.getEncoder().encodeToString(buffer.array());
        var body = mapper.createObjectNode();
        var chunks = body.putArray("chunks");
        for (int i = first; i < first + count; i++) {
            var chunk = chunks.addObject().put("chunkId", file + ":e" + i + "#0").put("text", TEXT)
                    .put("contentSha256", "a".repeat(64)).put("vectorB64", vector);
            chunk.putArray("sectionPath").add("복구");
            var ref = chunk.putArray("sourceRefs").addObject().put("elementId", "e" + i);
            ref.putObject("loc").put("page", 1);
            ref.putObject("textRange").put("start", 0).put("end", TEXT.codePointCount(0, TEXT.length()));
        }
        return mapper.writeValueAsBytes(body);
    }

    private void serveByKey(Map<String, byte[]> objects) {
        doAnswer(invocation -> {
            GetObjectRequest request = invocation.getArgument(0);
            byte[] data = objects.get(request.key());
            if (data == null) {
                return CompletableFuture.failedFuture(S3Exception.builder().statusCode(404).message("missing").build());
            }
            return response(data);
        }).when(s3).getObject(any(GetObjectRequest.class),
                org.mockito.ArgumentMatchers.<AsyncResponseTransformer<GetObjectResponse, ResponsePublisher<GetObjectResponse>>>any());
    }

    private void markPreviouslySucceeded() {
        db.sql("UPDATE project_file_embedding_jobs SET status='SUCCEEDED' WHERE job_id=:id")
                .bind("id", job).then().block(WAIT);
    }

    private void serveLegacy(String parsedHash, String title) {
        serveLegacy(parsedHash, title, element -> {});
    }

    private void serveLegacy(String parsedHash, String title, Consumer<ObjectNode> changeParsedFigure) {
        var legacy = artifactNode(2);
        legacy.remove("schema");
        var first = (ObjectNode) legacy.path("chunks").get(0);
        first.remove("sourceRefs");
        first.put("elementId", "e0").put("text", "복구\n" + title + "\n생성 요약\n" + TEXT);
        var second = (ObjectNode) legacy.path("chunks").get(1);
        second.remove("sourceRefs");
        second.put("elementId", "e1").put("text", "복구\n생성 설명만 있음");
        var parsed = mapper.createObjectNode().put("schema", "ptssam.parse/v1");
        parsed.putObject("source").put("sha256", parsedHash);
        var elements = parsed.putArray("elements");
        var figure = elements.addObject().put("id", "e0").put("type", "figure").put("text", TEXT);
        figure.putObject("loc").put("page", 12).putArray("bbox").add(12).add(44).add(100).add(92);
        figure.putObject("figure").put("asset", "assets/figure.png").putObject("analysis")
                .put("title", title).put("description", "생성 요약");
        var generatedOnly = elements.addObject().put("id", "e1").put("type", "figure").put("text", "");
        generatedOnly.putObject("loc").put("page", 13);
        generatedOnly.putObject("figure").putObject("analysis").put("description", "생성 설명만 있음");
        for (ObjectNode element : List.of(figure, generatedOnly)) {
            element.putArray("section_path").add("복구");
        }
        first.set("loc", figure.get("loc").deepCopy());
        first.put("asset", "assets/figure.png");
        second.set("loc", generatedOnly.get("loc").deepCopy());
        second.putNull("asset");
        changeParsedFigure.accept(figure);
        serveLegacyArtifacts(legacy, parsed);
    }

    private void configureLegacyChunk(ObjectNode chunk, ObjectNode element, int part, String searchText) {
        String elementId = element.path("id").asString();
        chunk.remove("sourceRefs");
        chunk.put("chunkId", file + ":" + elementId + "#" + part).put("elementId", elementId)
                .put("text", "복구\n" + searchText);
        chunk.set("loc", element.get("loc").deepCopy());
        chunk.put("asset", element.path("figure").path("asset").asString(null));
        element.putArray("section_path").add("복구");
    }

    private void serveLegacyArtifacts(ObjectNode legacy, ObjectNode parsed) {
        byte[] embedding = mapper.writeValueAsBytes(legacy);
        byte[] source = mapper.writeValueAsBytes(parsed);
        doAnswer(invocation -> {
            GetObjectRequest request = invocation.getArgument(0);
            return response(request.key().endsWith("/parsed/doc.json") ? source : embedding);
        }).when(s3).getObject(any(GetObjectRequest.class),
                org.mockito.ArgumentMatchers.<AsyncResponseTransformer<GetObjectResponse, ResponsePublisher<GetObjectResponse>>>any());
    }

    private void completeEmbedding() {
        results.applyFileEmbeddingResult(job, SUCCESS).block(WAIT);
    }

    private void makeDue() {
        db.sql("UPDATE project_file_embedding_jobs SET next_index_at=CURRENT_TIMESTAMP WHERE job_id=:job")
                .bind("job", job).then().block(WAIT);
    }

    private Map<String, Object> indexState() {
        return db.sql("""
                SELECT status, index_status, artifact_key, index_attempts, embedding_model, index_error_code
                FROM project_file_embedding_jobs WHERE job_id=:job
                """).bind("job", job).fetch().one().block(WAIT);
    }

    private long chunkCount() {
        return db.sql("SELECT COUNT(*) FROM project_file_chunks WHERE embedding_job_id=:job")
                .bind("job", job).mapValue(Long.class).one().block(WAIT);
    }

    private String artifactKey() {
        return "projects/%d/files/%d/file-jobs/v1/embeddings/%s.json".formatted(project, file, job);
    }

    private byte[] artifact(int count) {
        return mapper.writeValueAsBytes(artifactNode(count));
    }

    private ObjectNode artifactNode(int count) {
        var body = mapper.createObjectNode().put("schema", "ptssam.embedding/v2")
                .put("projectId", Long.toString(project)).put("fileId", Long.toString(file))
                .put("sourceSha256", sourceHash).put("model", "BAAI/bge-m3").put("dimensions", 1024);
        var chunks = body.putArray("chunks");
        for (int i = 0; i < count; i++) {
            var chunk = chunks.addObject().put("chunkId", file + ":e" + i + "#0").put("text", TEXT)
                    .put("contentSha256", "a".repeat(64));
            chunk.putArray("sectionPath").add("복구");
            var ref = chunk.putArray("sourceRefs").addObject().put("elementId", "e" + i);
            ref.putObject("loc").put("page", 1);
            ref.putObject("textRange").put("start", 0).put("end", TEXT.codePointCount(0, TEXT.length()));
            var vector = chunk.putArray("vector");
            for (int j = 0; j < 1024; j++) vector.add(0.25);
        }
        return body;
    }

    private void serve(byte[] bytes) {
        doAnswer(invocation -> response(bytes)).when(s3).getObject(any(GetObjectRequest.class),
                org.mockito.ArgumentMatchers.<AsyncResponseTransformer<GetObjectResponse, ResponsePublisher<GetObjectResponse>>>any());
    }

    private void serveFuture(CompletableFuture<ResponsePublisher<GetObjectResponse>> first,
                             CompletableFuture<ResponsePublisher<GetObjectResponse>> next) {
        org.mockito.Mockito.when(s3.getObject(any(GetObjectRequest.class),
                org.mockito.ArgumentMatchers.<AsyncResponseTransformer<GetObjectResponse, ResponsePublisher<GetObjectResponse>>>any()))
                .thenReturn(first, next);
    }

    private static CompletableFuture<ResponsePublisher<GetObjectResponse>> response(byte[] data) {
        int middle = data.length / 2;
        var stream = SdkPublisher.adapt(Flux.just(ByteBuffer.wrap(data, 0, middle).slice(),
                ByteBuffer.wrap(data, middle, data.length - middle).slice()));
        var headers = GetObjectResponse.builder().contentLength((long) data.length).build();
        return CompletableFuture.completedFuture(new ResponsePublisher<>(headers, stream));
    }
}
