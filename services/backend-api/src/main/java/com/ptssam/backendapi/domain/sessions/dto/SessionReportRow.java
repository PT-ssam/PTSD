package com.ptssam.backendapi.domain.sessions.dto;

import com.ptssam.backendapi.domain.sessions.entity.SessionStatus;

import java.util.List;

public record SessionReportRow(SessionStatus status, String jobStatus, String reportVersion, String reportJson,
                               String errorCode, List<String> bookmarkedQuestionRefs, Integer progressPercent) {}
