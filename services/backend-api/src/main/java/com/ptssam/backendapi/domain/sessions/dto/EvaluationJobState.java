package com.ptssam.backendapi.domain.sessions.dto;

import java.time.OffsetDateTime;

public record EvaluationJobState(long sessionId, long projectId, long userId, int attemptNo, int dispatchAttempts,
                                 String jobStatus, String sessionStatus, String errorCode,
                                 OffsetDateTime nextDispatchAt) {}
