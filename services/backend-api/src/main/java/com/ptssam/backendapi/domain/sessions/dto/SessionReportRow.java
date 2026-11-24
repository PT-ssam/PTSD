package com.ptssam.backendapi.domain.sessions.dto;

import com.ptssam.backendapi.domain.sessions.entity.SessionStatus;

public record SessionReportRow(SessionStatus status, String jobStatus, String reportVersion, String reportJson,
                               String errorCode) {}
