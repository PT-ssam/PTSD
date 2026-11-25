package com.ptssam.backendapi.domain.projects.dto;

import java.util.List;
import java.util.Map;
import java.util.UUID;

public record InitialDraftRequest(UUID jobId, String projectId, List<InitialDraftFile> files,
                                  Map<String, List<InitialDraftOption>> options, String submittedAt) {}
