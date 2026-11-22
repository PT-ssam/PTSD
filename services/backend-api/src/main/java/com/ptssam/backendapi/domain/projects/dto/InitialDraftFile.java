package com.ptssam.backendapi.domain.projects.dto;

import java.util.UUID;

public record InitialDraftFile(String fileId, String fileType, UUID embeddingJobId) {}
