package com.ptssam.backendapi.domain.projects.dto;

public record FileParsingDispatch(DocumentJobClaim claim, long projectId, long fileId,
                                  String fileType, String storageKey, String docJsonKey) {}
