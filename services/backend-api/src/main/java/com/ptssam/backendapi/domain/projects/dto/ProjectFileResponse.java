package com.ptssam.backendapi.domain.projects.dto;

import com.ptssam.backendapi.domain.projects.entity.ProjectFileType;

public record ProjectFileResponse (
        String fileId,
        ProjectFileType fileType,
        String originalName,
        long fileSize,
        String status //TODO: ENUM으로 교체예정
){
}
