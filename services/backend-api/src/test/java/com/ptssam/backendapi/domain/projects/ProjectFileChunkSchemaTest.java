package com.ptssam.backendapi.domain.projects;

import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.core.NestedExceptionUtils;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.TestPropertySource;
import org.springframework.transaction.ReactiveTransactionManager;
import org.springframework.transaction.reactive.TransactionalOperator;
import reactor.core.publisher.Mono;
import reactor.test.StepVerifier;

import java.time.Duration;
import java.util.UUID;
import java.util.function.Function;

import static org.assertj.core.api.Assertions.assertThat;

@SpringBootTest(properties = {"app.dev-seed.enabled=false", "app.file-embedding.dispatch.enabled=false"})
@ActiveProfiles({"local", "test"})
@TestPropertySource("classpath:application-test.properties")
@DisplayName("[저장소] 문서 청크 · 스키마")
class ProjectFileChunkSchemaTest {
    private static final Duration TIMEOUT = Duration.ofSeconds(10);
    private static final String SOURCE_REFS = """
            [{"elementId":"e00001","loc":{"page":1,"bbox":[10,20,30,40]},"textRange":{"start":0,"end":5}},
             {"elementId":"e00002","loc":{"page":1,"bbox":[10,42,30,62]},"textRange":{"start":6,"end":10}}]
            """;

    @Autowired DatabaseClient db;
    @Autowired ReactiveTransactionManager transactions;

    @Test
    @DisplayName("인용 원문, 섹션 경로, 요소별 출처와 1024차원 벡터를 함께 저장한다")
    void storesChunkWithSource() {
        var result = withJob(job -> insertChunk(job.id(), "chunk-1", 0, 1024, SOURCE_REFS)
                .then(db.sql("""
                        SELECT chunk_text = '예시 문단 두번째줄'
                            AND section_path = '["운영 계획"]'::jsonb
                            AND source_refs = CAST(:refs AS jsonb)
                            AND public.vector_dims(embedding) = 1024
                        FROM project_file_chunks WHERE embedding_job_id = :job
                        """).bind("refs", SOURCE_REFS).bind("job", job.id()).mapValue(Boolean.class).one()));

        StepVerifier.create(result).expectNext(true).expectComplete().verify(TIMEOUT);
    }

    @ParameterizedTest(name = "{0}")
    @CsvSource({
            "같은 키를 다시 사용하면 거절, chunk-1, 1, project_file_chunks_job_key_uq",
            "같은 순번을 다시 사용하면 거절, chunk-2, 0, project_file_chunks_job_order_uq"
    })
    @DisplayName("임베딩 작업 내 청크 키와 순번은 중복될 수 없다")
    void rejectsDuplicateChunk(String label, String key, int order, String constraint) {
        var result = withJob(job -> insertChunk(job.id(), "chunk-1", 0, 1024, SOURCE_REFS)
                .then(insertChunk(job.id(), key, order, 1024, SOURCE_REFS)));

        assertRejected(result, constraint);
    }

    @Test
    @DisplayName("임베딩 차원이 1024와 다르면 저장할 수 없다")
    void rejectsWrongVectorDimensions() {
        assertRejected(withJob(job -> insertChunk(job.id(), "chunk-1", 0, 3, SOURCE_REFS)),
                "expected 1024 dimensions");
    }

    @Test
    @DisplayName("출처는 JSON 배열로만 저장할 수 있다")
    void rejectsNonArraySourceRefs() {
        assertRejected(withJob(job -> insertChunk(job.id(), "chunk-1", 0, 1024, "{}")),
                "project_file_chunks_source_refs_check");
    }

    @Test
    @DisplayName("기존 임베딩 성공 행은 유지하고 키를 받은 뒤 적재 대기와 완료를 기록한다")
    void indexesPreviouslySucceededJob() {
        var result = withJob(job -> db.sql("""
                        SELECT status = 'SUCCEEDED' AND index_status IS NULL AND index_attempts = 0
                        FROM project_file_embedding_jobs WHERE job_id = :job
                        """).bind("job", job.id()).mapValue(Boolean.class).one()
                .flatMap(unindexed -> reserveIndex(job.id())
                        .then(insertChunk(job.id(), "chunk-1", 0, 1024, SOURCE_REFS))
                        .then(db.sql("""
                        UPDATE project_file_embedding_jobs
                        SET index_status = 'SUCCEEDED', embedding_model = 'BAAI/bge-m3',
                            next_index_at = NULL, indexed_at = CURRENT_TIMESTAMP
                        WHERE job_id = :job RETURNING index_status
                        """).bind("job", job.id()).mapValue(String.class).one())
                        .map(status -> unindexed && status.equals("SUCCEEDED"))));

        StepVerifier.create(result).expectNext(true).expectComplete().verify(TIMEOUT);
    }

    @Test
    @DisplayName("S3 결과 키가 비어 있으면 적재를 예약할 수 없다")
    void rejectsIndexReservationWithoutArtifactKey() {
        assertRejected(withJob(job -> db.sql("""
                        UPDATE project_file_embedding_jobs
                        SET index_status = 'PENDING', artifact_key = '  ', next_index_at = CURRENT_TIMESTAMP
                        WHERE job_id = :job
                        """).bind("job", job.id()).fetch().rowsUpdated()),
                "file_embedding_index_artifact_ck");
    }

    @Test
    @DisplayName("파일 취소로 파싱 작업을 지우면 임베딩 작업과 청크도 삭제되고 파일은 보존된다")
    void cascadesOnFileCancellation() {
        var result = withJob(job -> insertChunk(job.id(), "chunk-1", 0, 1024, SOURCE_REFS)
                .then(db.sql("UPDATE project_files SET deleted_at = CURRENT_TIMESTAMP WHERE id = :file")
                        .bind("file", job.fileId()).then())
                .then(db.sql("DELETE FROM project_file_parsing_jobs WHERE file_id = :file")
                        .bind("file", job.fileId()).then())
                .then(db.sql("""
                        SELECT deleted_at IS NOT NULL
                            AND NOT EXISTS (SELECT 1 FROM project_file_embedding_jobs WHERE job_id = :job)
                            AND NOT EXISTS (SELECT 1 FROM project_file_chunks WHERE embedding_job_id = :job)
                        FROM project_files WHERE id = :file
                        """).bind("job", job.id()).bind("file", job.fileId()).mapValue(Boolean.class).one()));

        StepVerifier.create(result).expectNext(true).expectComplete().verify(TIMEOUT);
    }

    private Mono<Long> insertChunk(UUID jobId, String key, int order, int dimensions, String refs) {
        return db.sql("""
                INSERT INTO project_file_chunks
                    (embedding_job_id, chunk_key, chunk_order, chunk_text, section_path, source_refs, embedding)
                VALUES (:job, :key, :ordinal, '예시 문단 두번째줄', '["운영 계획"]'::jsonb, CAST(:refs AS jsonb),
                        CAST(array_fill(0.5::real, ARRAY[CAST(:dimensions AS integer)]) AS public.vector))
                """).bind("job", jobId).bind("key", key).bind("ordinal", order)
                .bind("refs", refs).bind("dimensions", dimensions).fetch().rowsUpdated();
    }

    private Mono<Void> reserveIndex(UUID jobId) {
        return db.sql("""
                UPDATE project_file_embedding_jobs
                SET index_status = 'PENDING', artifact_key = 'embedding.json', next_index_at = CURRENT_TIMESTAMP
                WHERE job_id = :job
                """).bind("job", jobId).then();
    }

    private <T> Mono<T> withJob(Function<Job, Mono<T>> operation) {
        String email = UUID.randomUUID() + "@example.invalid";
        return TransactionalOperator.create(transactions).execute(transaction -> {
            transaction.setRollbackOnly();
            return createJob(email).flatMap(operation);
        }).singleOrEmpty();
    }

    private Mono<Job> createJob(String email) {
        return db.sql("""
                WITH owner AS (
                    INSERT INTO users (email, password, name)
                    VALUES (:email, 'unused', '청크 테스트') RETURNING id
                ), project AS (
                    INSERT INTO projects (user_id, title) SELECT id, '청크 테스트' FROM owner RETURNING id
                ), file AS (
                    INSERT INTO project_files (project_id, file_type, original_name, storage_key, content_sha256,
                                               file_extension, content_type, file_size, status)
                    SELECT id, 'RFP', 'sample.pdf', 'tests/' || id || '/source.pdf', repeat('a', 64),
                           'pdf', 'application/pdf', 1, 'UPLOADED' FROM project RETURNING id
                ), parsing AS (
                    INSERT INTO project_file_parsing_jobs (file_id, status)
                    SELECT id, 'SUCCEEDED' FROM file RETURNING file_id
                )
                INSERT INTO project_file_embedding_jobs (file_id, status)
                SELECT file_id, 'SUCCEEDED' FROM parsing RETURNING job_id, file_id
                """).bind("email", email)
                .map((row, metadata) -> new Job(row.get("job_id", UUID.class), row.get("file_id", Long.class)))
                .one();
    }

    private static void assertRejected(Mono<Long> result, String errorMessage) {
        StepVerifier.create(result)
                .expectErrorSatisfies(error ->
                        assertThat(NestedExceptionUtils.getMostSpecificCause(error)).hasMessageContaining(errorMessage))
                .verify(TIMEOUT);
    }

    private record Job(UUID id, long fileId) {}
}
