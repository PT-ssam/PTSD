package com.ptssam.backendapi.domain.projects.dto;

import com.ptssam.backendapi.domain.projects.entity.ProjectFileType;
import com.ptssam.backendapi.domain.projects.entity.ProjectStatus;
import com.ptssam.backendapi.domain.sessions.entity.SessionMode;

import java.math.BigDecimal;
import java.util.Map;

public record ProjectSearchResponse(
        String projectId,
        String title,
        ProjectStatus status,
        long analysisAttempt,
        String createdAt,
        String presentationAt,
        Map<ProjectFileType, Long> fileCounts,
        long uploadedFileCount,
        long parsedFileCount,
        long embeddedFileCount,
        long indexedFileCount,
        boolean fileIndexingEnabled,
        boolean personaQuestionsGenerating,
        long sessionCount,
        Map<SessionMode, Long> sessionCounts,
        String lastSessionStartedAt,
        Score latestScore,
        Score previousScore,
        ScoringSession scoringSession,
        PausedSession pausedSession,
        @lombok.With PreparationProgress preparationProgress
) {
    public record Score(String sessionId, long sessionNo, SessionMode mode, Metrics metrics, BigDecimal average) {}

    public record Metrics(BigDecimal accuracy, BigDecimal logic, BigDecimal persuasion, BigDecimal attitude) {}

    public record ScoringSession(String sessionId, long sessionNo, SessionMode mode, Integer progress) {}

    public record PausedSession(String sessionId, long sessionNo, SessionMode mode, Integer elapsedSec) {}
}
