package com.ptssam.backendapi.domain.projects.dto;

public record DocumentJobDispatch(DocumentJobClaim claim, long projectId, String filesJson) {}
