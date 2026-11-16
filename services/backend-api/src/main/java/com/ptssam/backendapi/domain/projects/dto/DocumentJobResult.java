package com.ptssam.backendapi.domain.projects.dto;

import com.ptssam.backendapi.domain.projects.entity.DocumentJobStatus;
public record DocumentJobResult(DocumentJobStatus status, String errorCode) {}
