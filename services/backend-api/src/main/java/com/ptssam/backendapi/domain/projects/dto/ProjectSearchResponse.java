package com.ptssam.backendapi.domain.projects.dto;

import com.ptssam.backendapi.domain.projects.entity.ProjectFileType;
import com.ptssam.backendapi.domain.projects.entity.ProjectStatus;

import java.util.Map;

public record ProjectSearchResponse(
        String projectId,
        String title,
        ProjectStatus status,
        String createdAt,
        String presentationAt,
        Map<ProjectFileType, Long> fileCounts,
        long uploadedFileCount,
        long parsedFileCount,
        long sessionCount,
        long practiceSessionCount,
        long realSessionCount,
        String lastSessionStartedAt
) {}
