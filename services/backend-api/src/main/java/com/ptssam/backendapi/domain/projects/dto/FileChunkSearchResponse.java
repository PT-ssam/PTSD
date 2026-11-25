package com.ptssam.backendapi.domain.projects.dto;

import com.fasterxml.jackson.annotation.JsonInclude;
import tools.jackson.databind.JsonNode;

public record FileChunkSearchResponse(
        IndexStatus indexStatus,
        JsonNode chunks,
        @JsonInclude(JsonInclude.Include.NON_NULL) String nextChunkId
) {
    public enum IndexStatus {
        READY, PENDING, FAILED, MODEL_MISMATCH
    }
}
