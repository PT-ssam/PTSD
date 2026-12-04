package com.ptssam.backendapi.domain.sessions.dto;

import com.ptssam.backendapi.domain.sessions.entity.SessionStatus;
import tools.jackson.databind.JsonNode;

import java.util.List;

public record SessionReportResponse(String sessionId, SessionStatus status, String reportVersion, JsonNode report,
                                    String errorCode, List<String> bookmarkedQuestionRefs, Integer progressPercent) {}
