package com.ptssam.backendapi.domain.projects.dto;

import tools.jackson.databind.JsonNode;

public record FileChunkSearchResponse(IndexStatus indexStatus, JsonNode chunks) {
    public enum IndexStatus {
        READY, PENDING, FAILED, MODEL_MISMATCH
    }
}
