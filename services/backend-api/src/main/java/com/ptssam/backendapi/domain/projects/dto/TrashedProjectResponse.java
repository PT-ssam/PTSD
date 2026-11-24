package com.ptssam.backendapi.domain.projects.dto;

import com.ptssam.backendapi.domain.projects.entity.ProjectStatus;

public record TrashedProjectResponse(String projectId, String title, ProjectStatus status,
                                     String createdAt, String presentationAt, String deletedAt) {}
