package com.ptssam.backendapi.domain.projects.dto;

import com.ptssam.backendapi.domain.sessions.entity.SessionMode;
import com.ptssam.backendapi.domain.sessions.entity.SessionStatus;

public record ProjectSessionSummary(
        String sessionId, SessionMode mode, long roundNumber, SessionStatus status,
        String startedAt, String endedAt
) {}
