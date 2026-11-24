package com.ptssam.backendapi.domain.sessions.dto;

import com.ptssam.backendapi.domain.sessions.entity.SessionMode;

import java.util.UUID;

public record EvaluationJobRequest(UUID jobId, int attemptNo, String sessionId, String projectId, SessionMode mode) {}
