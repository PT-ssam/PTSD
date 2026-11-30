package com.ptssam.backendapi.domain.projects.dto;

import com.ptssam.backendapi.domain.projects.entity.ProjectStatus;

public record ProjectAnalysisResponse(String projectId, ProjectStatus status, long analysisAttempt) {}
