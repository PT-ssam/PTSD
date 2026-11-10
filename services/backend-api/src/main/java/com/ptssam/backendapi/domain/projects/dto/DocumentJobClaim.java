package com.ptssam.backendapi.domain.projects.dto;

import java.time.OffsetDateTime;
import java.util.UUID;

public record DocumentJobClaim(UUID jobId, int attempt, OffsetDateTime nextDispatchAt) {}
