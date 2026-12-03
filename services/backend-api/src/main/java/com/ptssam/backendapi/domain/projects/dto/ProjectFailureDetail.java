package com.ptssam.backendapi.domain.projects.dto;

import com.ptssam.backendapi.domain.projects.entity.FailureStage;
import com.ptssam.backendapi.domain.projects.entity.ProjectFileType;

import java.util.List;

public record ProjectFailureDetail(List<FailedFile> failedFiles, long successfulFileCount, boolean fileIndexingEnabled) {
    public record FailedFile(String fileId, ProjectFileType fileType, String originalName, FailureStage stage,
                             String errorCode) {}
}
