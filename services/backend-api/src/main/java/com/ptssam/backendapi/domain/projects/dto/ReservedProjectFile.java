package com.ptssam.backendapi.domain.projects.dto;

public record ReservedProjectFile (
        long fileId,
        String originalName,
        String storageKey,
        boolean uploaded
){}
