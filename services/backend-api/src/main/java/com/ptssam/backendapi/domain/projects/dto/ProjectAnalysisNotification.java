package com.ptssam.backendapi.domain.projects.dto;

import com.ptssam.backendapi.domain.notifications.NotificationService;
import com.ptssam.backendapi.domain.projects.entity.ProjectStatus;
import io.r2dbc.spi.Row;
import reactor.core.publisher.Mono;

public record ProjectAnalysisNotification(long userId, long projectId, long attempt) {
    public static ProjectAnalysisNotification from(Row row) {
        return new ProjectAnalysisNotification(row.get("user_id", Long.class), row.get("id", Long.class),
                row.get("analysis_attempt", Long.class));
    }

    public Mono<Void> record(NotificationService notifications, ProjectStatus status) {
        String type = status == ProjectStatus.READY ? "PROJECT_ANALYSIS_DONE" : "PROJECT_ANALYSIS_FAILED";
        return notifications.record(userId, type, projectId, null, null,
                "project:" + projectId + ":" + attempt + ":" + status);
    }
}
