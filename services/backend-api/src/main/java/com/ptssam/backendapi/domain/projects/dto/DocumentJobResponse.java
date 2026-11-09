package com.ptssam.backendapi.domain.projects.dto;

import com.ptssam.backendapi.domain.projects.entity.DocumentJobStatus;
import com.ptssam.backendapi.domain.projects.entity.ProjectStatus;

public record DocumentJobResponse(ProjectStatus projectStatus, DocumentJobStatus jobStatus, String errorCode) {}
