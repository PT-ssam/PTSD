package com.ptssam.backendapi.domain.projects.dto;

import java.util.UUID;

public record DocumentJobDispatch(UUID jobId, long projectId, int attempt, String filesJson) {}
