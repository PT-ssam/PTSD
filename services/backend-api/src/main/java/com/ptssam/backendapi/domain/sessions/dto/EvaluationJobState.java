package com.ptssam.backendapi.domain.sessions.dto;

public record EvaluationJobState(long sessionId, int attemptNo, int dispatchAttempts,
                                 String jobStatus, String sessionStatus, String errorCode) {}
