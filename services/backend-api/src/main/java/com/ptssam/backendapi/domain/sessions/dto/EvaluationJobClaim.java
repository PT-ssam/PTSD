package com.ptssam.backendapi.domain.sessions.dto;

import com.ptssam.backendapi.domain.sessions.entity.SessionMode;

import java.time.OffsetDateTime;
import java.util.UUID;

public record EvaluationJobClaim(UUID jobId, long sessionId, long projectId, SessionMode mode, int attemptNo,
                                 int dispatchAttempts, OffsetDateTime leaseUntil) {}
