package com.ptssam.backendapi.domain.sessions.entity;

public enum SessionStatus {
    READY,
    IN_PROGRESS,
    ENDED,
    EVALUATING,
    EVALUATED,
    EVALUATION_FAILED,
    PAUSED,
    CANCELLED;

    public boolean connectable() {
        return this == READY || this == PAUSED;
    }
}
