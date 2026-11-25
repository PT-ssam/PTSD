package com.ptssam.backendapi.domain.projects.dto;

import com.fasterxml.jackson.annotation.JsonInclude;
import tools.jackson.databind.JsonNode;

import java.util.List;

public record FileChunkSearchResponse(
        IndexStatus indexStatus,
        JsonNode chunks,
        List<String> failedFileIds,
        JsonNode fileErrors,
        @JsonInclude(JsonInclude.Include.NON_NULL) String nextChunkId
) {
    public enum IndexStatus {
        READY, PARTIAL, PENDING, FAILED, MODEL_MISMATCH
    }
}
