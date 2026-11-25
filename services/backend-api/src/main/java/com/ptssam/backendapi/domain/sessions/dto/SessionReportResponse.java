package com.ptssam.backendapi.domain.sessions.dto;

import com.ptssam.backendapi.domain.sessions.entity.SessionStatus;
import tools.jackson.databind.JsonNode;

public record SessionReportResponse(String sessionId, SessionStatus status, String reportVersion, JsonNode report,
                                    String errorCode) {}
