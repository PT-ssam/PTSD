package com.ptssam.backendapi.domain.projects.dto;

import com.ptssam.backendapi.domain.projects.entity.ProjectStatus;

public record ProjectResponse(String projectId, ProjectStatus status){}