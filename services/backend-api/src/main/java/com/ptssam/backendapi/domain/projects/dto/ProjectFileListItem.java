package com.ptssam.backendapi.domain.projects.dto;

import com.ptssam.backendapi.domain.projects.entity.ProjectFileType;

public record ProjectFileListItem(
        String fileId,
        ProjectFileType fileType,
        String originalName,
        long fileSize,
        String status,
        String parsingStatus,
        String parsingErrorCode,
        boolean lockedDuringRepair
) {}
