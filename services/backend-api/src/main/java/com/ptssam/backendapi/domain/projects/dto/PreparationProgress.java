package com.ptssam.backendapi.domain.projects.dto;

public record PreparationProgress(Stage stage, Integer percent, String trackingKey) {
    public enum Stage {
        FILE_ANALYSIS, PERSONA_GENERATION, QUESTION_GENERATION, QUESTION_REGENERATION, READY
    }
}
