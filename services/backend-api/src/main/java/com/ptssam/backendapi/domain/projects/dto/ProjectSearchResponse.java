package com.ptssam.backendapi.domain.projects.dto;

import com.ptssam.backendapi.domain.projects.entity.ProjectStatus;

// TODO: 목록에서 전해줄 데이터 이후, 추가필요
public record ProjectSearchResponse(
        String projectId,
        String title,
        ProjectStatus status,
        String createdAt,
        String presentationAt
) {}
