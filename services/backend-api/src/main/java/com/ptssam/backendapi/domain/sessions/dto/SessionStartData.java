package com.ptssam.backendapi.domain.sessions.dto;

import com.ptssam.backendapi.domain.sessions.entity.SessionMode;

import java.util.List;

public record SessionStartData(String sessionId, String projectId, SessionMode mode, long roundNo,
                               String personaSetId, List<String> participantPersonaIds) {}
