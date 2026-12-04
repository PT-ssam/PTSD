package com.ptssam.backendapi.domain.projects.dto;

import com.ptssam.backendapi.domain.projects.entity.DocumentJobStatus;
import com.ptssam.backendapi.domain.projects.entity.ProjectStatus;
import com.ptssam.backendapi.domain.projects.entity.FailureStage;

// TODO: 이후 프로젝트 디테일 페이지 구성에 따라 변경
public record ProjectDetailResponse(
        String projectId,
        String title,
        ProjectStatus status,
        String createdAt,
        String presentationAt,
        DocumentJobStatus jobStatus,
        String errorCode,
        InitialPersonaGeneration initialPersonaGeneration,
        long analysisAttempt,
        boolean canRetry,
        boolean canRepairFiles,
        FailureStage failureStage,
        ProjectFailureDetail failureDetail,
        @lombok.With PreparationProgress preparationProgress
) {
    public record InitialPersonaGeneration(String personaSetId, String generationStatus, String errorCode) {}
}
