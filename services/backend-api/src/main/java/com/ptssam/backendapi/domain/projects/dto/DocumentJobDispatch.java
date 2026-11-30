package com.ptssam.backendapi.domain.projects.dto;

import java.time.OffsetDateTime;

public record DocumentJobDispatch(DocumentJobClaim claim, long projectId, String filesJson, OffsetDateTime createdAt,
                                  long analysisAttempt) {}
