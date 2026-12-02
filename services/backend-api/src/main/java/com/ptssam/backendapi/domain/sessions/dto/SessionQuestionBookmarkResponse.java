package com.ptssam.backendapi.domain.sessions.dto;

import java.time.OffsetDateTime;

public record SessionQuestionBookmarkResponse(String sessionId, String questionRef, String question,
                                              OffsetDateTime createdAt) {}
