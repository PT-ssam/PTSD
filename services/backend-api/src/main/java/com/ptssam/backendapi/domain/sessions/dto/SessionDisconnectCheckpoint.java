package com.ptssam.backendapi.domain.sessions.dto;

public record SessionDisconnectCheckpoint(long activeElapsedMillis, String lastDeliveredTurnId) {}
