package com.ptssam.backendapi.domain.notifications;

import java.time.OffsetDateTime;

public record NotificationItem(String notificationId, String type, String projectId, String projectTitle,
                               String sessionId, String sessionMode, Long sessionSeq, String personaSetId,
                               OffsetDateTime createdAt, OffsetDateTime readAt) {}
