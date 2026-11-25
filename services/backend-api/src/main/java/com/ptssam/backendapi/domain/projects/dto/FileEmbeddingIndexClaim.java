package com.ptssam.backendapi.domain.projects.dto;

import java.time.OffsetDateTime;
import java.util.UUID;

public record FileEmbeddingIndexClaim(
        UUID jobId,
        String artifactKey,
        long projectId,
        long fileId,
        String sourceSha256,
        int completedAttempts,
        OffsetDateTime leaseUntil
) {}
