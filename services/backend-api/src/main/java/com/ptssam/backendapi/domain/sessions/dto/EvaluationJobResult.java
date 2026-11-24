package com.ptssam.backendapi.domain.sessions.dto;

import tools.jackson.databind.JsonNode;

public record EvaluationJobResult(int attemptNo, String status, String errorCode, String reportVersion, JsonNode report) {
    public boolean succeeded() {
        return "SUCCEEDED".equals(status);
    }
}
