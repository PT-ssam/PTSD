package com.ptssam.backendapi.domain.projects.dto;

import com.ptssam.backendapi.domain.projects.entity.ProjectStatus;

import java.util.UUID;

public record ProjectAnalysisRetryState(ProjectStatus status, long attempt, UUID failedDocumentJob, UUID failedPersonaJob) {}
