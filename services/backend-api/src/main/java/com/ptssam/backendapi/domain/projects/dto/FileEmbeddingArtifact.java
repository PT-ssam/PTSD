package com.ptssam.backendapi.domain.projects.dto;

import tools.jackson.databind.JsonNode;

import java.util.List;

public record FileEmbeddingArtifact(
        String schema,
        String projectId,
        String fileId,
        String sourceSha256,
        String model,
        int dimensions,
        List<Chunk> chunks
) {
    public record Chunk(
            String chunkId,
            String text,
            List<String> sectionPath,
            List<JsonNode> sourceRefs,
            List<Float> vector,
            String elementId,
            JsonNode loc,
            JsonNode asset
    ) {}
}
