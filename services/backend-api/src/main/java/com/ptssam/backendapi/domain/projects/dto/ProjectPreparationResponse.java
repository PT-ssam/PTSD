package com.ptssam.backendapi.domain.projects.dto;

import com.ptssam.backendapi.domain.projects.entity.ProjectStatus;

public record ProjectPreparationResponse(String projectId, ProjectStatus status, PreparationProgress preparationProgress,
                                         ProjectSearchResponse.ScoringSession scoringSession) {}
