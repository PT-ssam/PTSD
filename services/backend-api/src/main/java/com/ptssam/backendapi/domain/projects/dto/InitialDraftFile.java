package com.ptssam.backendapi.domain.projects.dto;

import com.fasterxml.jackson.annotation.JsonInclude;
import java.util.UUID;

public record InitialDraftFile(String fileId, String fileType, UUID embeddingJobId,
                               @JsonInclude(JsonInclude.Include.NON_NULL) String docJsonKey) {}
