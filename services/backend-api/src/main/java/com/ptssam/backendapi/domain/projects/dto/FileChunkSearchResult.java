package com.ptssam.backendapi.domain.projects.dto;

public record FileChunkSearchResult(
        boolean scopeFound,
        long fileCount,
        long readyCount,
        long failedCount,
        long mismatchedCount,
        String chunks,
        String fileErrors,
        Long nextChunkId
) {}
