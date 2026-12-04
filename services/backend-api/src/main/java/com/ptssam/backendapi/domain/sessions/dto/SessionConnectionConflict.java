package com.ptssam.backendapi.domain.sessions.dto;

public record SessionConnectionConflict(Reason reason, String projectId, String projectTitle, String sessionId) {
    public enum Reason { SAME_SESSION_IN_USE, OTHER_SESSION_PAUSED, OTHER_SESSION_IN_USE }
}
