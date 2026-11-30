package com.ptssam.backendapi.domain.projects.service;

import java.util.concurrent.atomic.AtomicInteger;
import java.util.Set;
import java.util.Base64;
import java.util.ArrayList;
import java.nio.ByteOrder;
import java.nio.ByteBuffer;
import com.ptssam.backendapi.domain.projects.dto.FileEmbeddingManifest;
import com.ptssam.backendapi.domain.projects.dto.FileEmbeddingArtifact;
import com.ptssam.backendapi.domain.projects.dto.FileEmbeddingIndexClaim;
import com.ptssam.backendapi.domain.projects.repository.FileEmbeddingIndexRepository;
import com.ptssam.backendapi.global.config.FileEmbeddingIndexConfiguration;
import com.ptssam.backendapi.global.config.S3ClientConfiguration.S3Properties;
import com.ptssam.backendapi.global.db.JobLockTimeout;
import lombok.extern.slf4j.Slf4j;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.core.io.buffer.DataBuffer;
import org.springframework.core.io.buffer.DataBufferLimitException;
import org.springframework.core.io.buffer.DataBufferUtils;
import org.springframework.core.io.buffer.DefaultDataBufferFactory;
import org.springframework.scheduling.annotation.EnableScheduling;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;
import org.springframework.transaction.ReactiveTransactionManager;
import org.springframework.transaction.reactive.TransactionalOperator;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;
import reactor.core.scheduler.Schedulers;
import software.amazon.awssdk.core.async.AsyncResponseTransformer;
import software.amazon.awssdk.services.s3.S3AsyncClient;
import software.amazon.awssdk.services.s3.model.GetObjectRequest;
import software.amazon.awssdk.services.s3.model.S3Exception;
import tools.jackson.core.JacksonException;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.ObjectMapper;

import java.io.IOException;
import java.io.InputStream;
import java.time.Duration;
import java.util.HashSet;
import java.util.List;
import java.util.function.Function;

@Slf4j
@Component
@EnableScheduling
@ConditionalOnProperty(name = {"aws.s3.enabled", FileEmbeddingIndexConfiguration.ENABLED_PROPERTY}, havingValue = "true")
public class FileEmbeddingIndexer {
    private static final String MANIFEST_SCHEMA = "ptssam.embedding/v3";
    private static final String VECTOR_ENCODING = "f32le-base64";
    private static final int MAX_CHUNKS = 200_000;
    private static final String ARTIFACT_SCHEMA = "ptssam.embedding/v2";
    private static final int DIMENSIONS = 1024;
    private static final int CONCURRENCY = 2;
    private static final int INSERT_BATCH_SIZE = 64;
    private static final int MAX_ARTIFACT_BYTES = 64 * 1024 * 1024;
    private static final Duration READ_TIMEOUT = Duration.ofSeconds(30);
    private static final Duration LEASE = Duration.ofMinutes(2);
    private static final List<Duration> RETRY_DELAYS = List.of(
            Duration.ofSeconds(2), Duration.ofSeconds(5), Duration.ofSeconds(15));

    private final FileEmbeddingIndexRepository indexes;
    private final S3AsyncClient s3;
    private final String bucket;
    private final ObjectMapper mapper;
    private final TransactionalOperator transaction;
    private final JobLockTimeout lockTimeout;

    public FileEmbeddingIndexer(FileEmbeddingIndexRepository indexes, S3AsyncClient s3, S3Properties properties,
                                ObjectMapper mapper, ReactiveTransactionManager transactions, JobLockTimeout lockTimeout) {
        this.indexes = indexes;
        this.s3 = s3;
        this.bucket = properties.bucket();
        this.mapper = mapper;
        this.transaction = TransactionalOperator.create(transactions);
        this.lockTimeout = lockTimeout;
    }

    @Scheduled(fixedDelayString = "${app.file-embedding.index.poll-delay:1000}")
    public Mono<Void> indexDueJobs() {
        return Mono.defer(() -> indexes.claimDue(CONCURRENCY, LEASE)
                .collectList().flatMapMany(Flux::fromIterable)
                .flatMap(this::index, CONCURRENCY).then());
    }

    private Mono<Void> index(FileEmbeddingIndexClaim claim) {
        return readObject(claim.artifactKey(), mapper::readTree)
                .flatMap(root -> MANIFEST_SCHEMA.equals(root.path("schema").asString(null))
                        ? saveParts(claim, validateManifest(decodeTree(root, FileEmbeddingManifest.class), claim))
                        : readArtifact(claim, root).flatMap(artifact -> save(claim, artifact)))
                .onErrorResume(IndexFailure.class, failure -> recordFailure(claim, failure))
                .onErrorResume(error -> {
                    log.warn("파일 임베딩 적재 상태 기록 실패 jobId={} 오류={}", claim.jobId(),
                            error.getClass().getSimpleName());
                    return Mono.empty();
                });
    }

    private Mono<FileEmbeddingArtifact> readArtifact(FileEmbeddingIndexClaim claim, JsonNode root) {
        return Mono.fromCallable(() -> decodeTree(root, FileEmbeddingArtifact.class))
                .map(artifact -> validateHeader(artifact, claim))
                .flatMap(artifact -> artifact.schema() == null ? restoreLegacy(artifact, claim) : Mono.just(artifact))
                .map(FileEmbeddingIndexer::validateChunks);
    }

    private Mono<FileEmbeddingArtifact> restoreLegacy(FileEmbeddingArtifact artifact, FileEmbeddingIndexClaim claim) {
        String parsedKey = "projects/%d/files/%d/file-jobs/v1/parsed/doc.json"
                .formatted(claim.projectId(), claim.fileId());
        return readObject(parsedKey, mapper::readTree)
                .map(parsed -> new FileEmbeddingArtifact(ARTIFACT_SCHEMA, artifact.projectId(), artifact.fileId(),
                        artifact.sourceSha256(), artifact.model(), artifact.dimensions(),
                        LegacyFileEmbeddingArtifact.restore(artifact, parsed)))
                .onErrorMap(IllegalArgumentException.class,
                        error -> new IndexFailure("LEGACY_EMBEDDING_SOURCE_MISMATCH", false));
    }

    private <T> T decodeTree(JsonNode root, Class<T> type) {
        try {
            var decoded = mapper.treeToValue(root, type);
            if (decoded == null) throw new IndexFailure("INVALID_EMBEDDING_ARTIFACT", false);
            return decoded;
        } catch (JacksonException | IllegalArgumentException error) {
            throw new IndexFailure("INVALID_EMBEDDING_ARTIFACT", false);
        }
    }

    private static FileEmbeddingManifest validateManifest(FileEmbeddingManifest manifest, FileEmbeddingIndexClaim claim) {
        // part 키는 manifest 옆 디렉터리(<manifest>.json → <manifest>/part-NNNN.json)만 허용한다.
        // 버전 경로(dev/YYYY.MM.DD/projects/…)도 그대로 따르고, 다른 파일·프로젝트 산출물은 읽지 않는다.
        String key = claim.artifactKey();
        String prefix = (key.endsWith(".json") ? key.substring(0, key.length() - 5) : key) + "/";
        if (!Long.toString(claim.projectId()).equals(manifest.projectId())
                || !Long.toString(claim.fileId()).equals(manifest.fileId())
                || !claim.sourceSha256().equals(manifest.sourceSha256())
                || manifest.dimensions() != DIMENSIONS || blank(manifest.model()) || manifest.model().length() > 128
                || !VECTOR_ENCODING.equals(manifest.vectorEncoding())
                || manifest.chunkCount() < 1 || manifest.chunkCount() > MAX_CHUNKS
                || manifest.parts() == null || manifest.parts().isEmpty()
                || manifest.parts().stream().anyMatch(part -> part == null || part.count() < 1
                        || blank(part.key()) || !part.key().startsWith(prefix) || part.key().contains(".."))
                || manifest.parts().stream().mapToLong(FileEmbeddingManifest.Part::count).sum() != manifest.chunkCount()) {
            throw new IndexFailure("INVALID_EMBEDDING_ARTIFACT", false);
        }
        return manifest;
    }

    private static List<FileEmbeddingArtifact.Chunk> decodePart(FileEmbeddingManifest.PartBody body,
                                                                FileEmbeddingManifest.Part part, Set<String> keys) {
        if (body.chunks() == null || body.chunks().size() != part.count()) {
            throw new IndexFailure("INVALID_EMBEDDING_ARTIFACT", false);
        }
        var chunks = new ArrayList<FileEmbeddingArtifact.Chunk>(body.chunks().size());
        for (var item : body.chunks()) {
            if (item == null) throw new IndexFailure("INVALID_EMBEDDING_ARTIFACT", false);
            var chunk = new FileEmbeddingArtifact.Chunk(item.chunkId(), item.text(), item.sectionPath(),
                    item.sourceRefs(), decodeVector(item.vectorB64()), null, null, null);
            if (!validChunk(chunk) || !keys.add(chunk.chunkId())) {
                throw new IndexFailure("INVALID_EMBEDDING_ARTIFACT", false);
            }
            chunks.add(chunk);
        }
        return chunks;
    }

    private static List<Float> decodeVector(String encoded) {
        if (encoded == null) return null;
        byte[] bytes;
        try {
            bytes = Base64.getDecoder().decode(encoded);
        } catch (IllegalArgumentException error) {
            return null;
        }
        if (bytes.length != DIMENSIONS * Float.BYTES) return null;
        var floats = ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN).asFloatBuffer();
        var vector = new ArrayList<Float>(DIMENSIONS);
        for (int i = 0; i < DIMENSIONS; i++) vector.add(floats.get(i));
        return vector;
    }

    private <T> Mono<T> readObject(String key, Function<InputStream, T> decoder) {
        var request = GetObjectRequest.builder().bucket(bucket).key(key).build();
        // SDK의 첫 자격 증명 조회가 이벤트 루프를 막지 않게 한다.
        return Mono.fromFuture(() -> s3.getObject(request, AsyncResponseTransformer.toPublisher()))
                .subscribeOn(Schedulers.boundedElastic())
                .flatMap(response -> DataBufferUtils.join(Flux.from(response)
                        .map(DefaultDataBufferFactory.sharedInstance::wrap), MAX_ARTIFACT_BYTES))
                .timeout(READ_TIMEOUT)
                .onErrorMap(DataBufferLimitException.class,
                        cause -> new IndexFailure(FileEmbeddingIndexRepository.ARTIFACT_TOO_LARGE, false))
                .onErrorMap(error -> !(error instanceof IndexFailure), FileEmbeddingIndexer::readFailure)
                .switchIfEmpty(Mono.error(new IndexFailure("INVALID_EMBEDDING_ARTIFACT", false)))
                .publishOn(Schedulers.boundedElastic())
                .map(buffer -> decode(buffer, decoder))
                .doOnDiscard(DataBuffer.class, DataBufferUtils::release);
    }

    private static IndexFailure readFailure(Throwable cause) {
        String code = cause instanceof S3Exception s3Error && s3Error.statusCode() == 404
                ? "EMBEDDING_ARTIFACT_NOT_FOUND" : "EMBEDDING_ARTIFACT_READ_FAILED";
        return new IndexFailure(code, true);
    }

    private static <T> T decode(DataBuffer buffer, Function<InputStream, T> decoder) {
        try (var input = buffer.asInputStream()) {
            var decoded = decoder.apply(input);
            if (decoded == null) throw new IndexFailure("INVALID_EMBEDDING_ARTIFACT", false);
            return decoded;
        } catch (JacksonException | IOException error) {
            throw new IndexFailure("INVALID_EMBEDDING_ARTIFACT", false);
        } finally {
            DataBufferUtils.release(buffer);
        }
    }

    private static FileEmbeddingArtifact validateHeader(FileEmbeddingArtifact artifact, FileEmbeddingIndexClaim claim) {
        // 구형 산출물은 schema 필드가 없고, 명시된 버전은 v2만 받는다.
        if (artifact.schema() != null && !ARTIFACT_SCHEMA.equals(artifact.schema())) {
            throw new IndexFailure("UNSUPPORTED_EMBEDDING_ARTIFACT", false);
        }
        if (!Long.toString(claim.projectId()).equals(artifact.projectId())
                || !Long.toString(claim.fileId()).equals(artifact.fileId())
                || !claim.sourceSha256().equals(artifact.sourceSha256())
                || artifact.dimensions() != DIMENSIONS || blank(artifact.model()) || artifact.model().length() > 128
                || artifact.chunks() == null || artifact.chunks().isEmpty()) {
            throw new IndexFailure("INVALID_EMBEDDING_ARTIFACT", false);
        }
        return artifact;
    }

    private static FileEmbeddingArtifact validateChunks(FileEmbeddingArtifact artifact) {
        if (artifact.chunks().isEmpty()) {
            throw new IndexFailure("INVALID_EMBEDDING_ARTIFACT", false);
        }
        var keys = new HashSet<String>();
        for (var chunk : artifact.chunks()) {
            if (!validChunk(chunk) || !keys.add(chunk.chunkId())) {
                throw new IndexFailure("INVALID_EMBEDDING_ARTIFACT", false);
            }
        }
        return artifact;
    }

    private static boolean validChunk(FileEmbeddingArtifact.Chunk chunk) {
        if (chunk == null || blank(chunk.chunkId()) || blank(chunk.text())
                || chunk.sectionPath() == null || chunk.sectionPath().stream().anyMatch(FileEmbeddingIndexer::blank)
                || chunk.sourceRefs() == null || chunk.sourceRefs().isEmpty()
                || chunk.vector() == null || chunk.vector().size() != DIMENSIONS
                || chunk.vector().stream().anyMatch(value -> value == null || !Float.isFinite(value))) {
            return false;
        }
        // AI가 보낸 원문 구간은 UTF-16 인덱스가 아닌 유니코드 코드 포인트 기준이다.
        int textLength = chunk.text().codePointCount(0, chunk.text().length());
        return chunk.sourceRefs().stream().allMatch(ref -> validSource(ref, textLength));
    }

    private static boolean validSource(JsonNode ref, int textLength) {
        if (ref == null || !ref.isObject() || !ref.path("elementId").isTextual()
                || blank(ref.path("elementId").asString()) || !ref.path("loc").isObject()) {
            return false;
        }
        JsonNode start = ref.path("textRange").path("start");
        JsonNode end = ref.path("textRange").path("end");
        return start.isIntegralNumber() && end.isIntegralNumber() && start.canConvertToInt() && end.canConvertToInt()
                && start.asInt() >= 0 && end.asInt() > start.asInt() && end.asInt() <= textLength;
    }

    private static boolean blank(String value) {
        return value == null || value.isBlank();
    }

    // S3 읽기가 끝난 뒤에만 트랜잭션을 열고, 배치 중 하나라도 실패하면 성공 표시까지 롤백한다.
    private Mono<Void> save(FileEmbeddingIndexClaim claim, FileEmbeddingArtifact artifact) {
        Mono<Void> operation = indexes.markIndexed(claim, artifact.model())
                .filter(updated -> updated == 1)
                .flatMapMany(updated -> Flux.range(0, (artifact.chunks().size() - 1) / INSERT_BATCH_SIZE + 1))
                .concatMap(batch -> {
                    int start = batch * INSERT_BATCH_SIZE;
                    int end = Math.min(start + INSERT_BATCH_SIZE, artifact.chunks().size());
                    return indexes.insertChunks(claim.jobId(), start,
                            mapper.writeValueAsString(artifact.chunks().subList(start, end)));
                })
                .then();
        return transaction.transactional(lockTimeout.apply(operation, "임베딩 적재가 잠시 지연되고 있습니다."))
                .onErrorMap(error -> new IndexFailure("EMBEDDING_INDEX_WRITE_FAILED", true));
    }

    private Mono<Void> recordFailure(FileEmbeddingIndexClaim claim, IndexFailure failure) {
        int attempt = claim.completedAttempts();
        boolean retry = failure.retry && attempt < RETRY_DELAYS.size();
        Duration delay = retry ? RETRY_DELAYS.get(attempt) : Duration.ZERO;
        return indexes.recordFailure(claim, failure.getMessage(), delay, retry)
                .doOnNext(updated -> {
                    if (updated == 1) {
                        log.warn("파일 임베딩 적재 실패 jobId={} 시도={} 재시도={} 오류={}",
                                claim.jobId(), attempt + 1, retry, failure.getMessage());
                    }
                }).then();
    }

    private static final class IndexFailure extends RuntimeException {
        private final boolean retry;

        private IndexFailure(String code, boolean retry) {
            super(code);
            this.retry = retry;
        }
    }

    // v3: 성공 표시 후 part 를 하나씩 읽어 같은 트랜잭션에 넣는다. 메모리에는 part 하나(기본 500청크)만 올라간다.
    // part 하나라도 잘못되면 성공 표시와 앞서 넣은 청크까지 모두 롤백한다.
    private Mono<Void> saveParts(FileEmbeddingIndexClaim claim, FileEmbeddingManifest manifest) {
        var keys = new HashSet<String>();
        var offset = new AtomicInteger();
        Mono<Void> operation = indexes.markIndexed(claim, manifest.model())
                .filter(updated -> updated == 1)
                .flatMapMany(updated -> Flux.fromIterable(manifest.parts()))
                .concatMap(part -> readObject(part.key(),
                                input -> mapper.readValue(input, FileEmbeddingManifest.PartBody.class))
                        .map(body -> decodePart(body, part, keys))
                        .flatMapMany(chunks -> {
                            int base = offset.getAndAdd(chunks.size());
                            return Flux.range(0, (chunks.size() - 1) / INSERT_BATCH_SIZE + 1)
                                    .concatMap(batch -> {
                                        int start = batch * INSERT_BATCH_SIZE;
                                        int end = Math.min(start + INSERT_BATCH_SIZE, chunks.size());
                                        return indexes.insertChunks(claim.jobId(), base + start,
                                                mapper.writeValueAsString(chunks.subList(start, end)));
                                    });
                        }))
                .then();
        return transaction.transactional(lockTimeout.apply(operation, "임베딩 적재가 잠시 지연되고 있습니다."))
                .onErrorMap(error -> !(error instanceof IndexFailure),
                        error -> new IndexFailure("EMBEDDING_INDEX_WRITE_FAILED", true));
    }
}
