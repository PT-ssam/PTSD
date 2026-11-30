package com.ptssam.backendapi.domain.projects.dto;

import tools.jackson.databind.JsonNode;

import java.util.List;

/**
 * ptssam.embedding/v3: 청크를 part 파일로 나눈 임베딩 산출물의 목록.
 * 청크 수와 관계없이 part 하나씩 읽어 적재하므로 BE 메모리 사용량이 일정하다.
 */
public record FileEmbeddingManifest(
        String schema,
        String projectId,
        String fileId,
        String sourceSha256,
        String model,
        int dimensions,
        String vectorEncoding,
        int chunkCount,
        List<Part> parts
) {
    public record Part(String key, int count) {}

    /** part 파일 본문. 벡터는 float32 little-endian 을 base64 로 담는다. */
    public record PartBody(List<PartChunk> chunks) {}

    public record PartChunk(
            String chunkId,
            String text,
            List<String> sectionPath,
            List<JsonNode> sourceRefs,
            String vectorB64
    ) {}
}
