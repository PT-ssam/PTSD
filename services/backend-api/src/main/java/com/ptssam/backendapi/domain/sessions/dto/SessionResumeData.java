package com.ptssam.backendapi.domain.sessions.dto;

import java.util.UUID;
import java.time.OffsetDateTime;

public record SessionResumeData(SessionStartData session, UUID token, int schemaVersion, long revision,
                                String snapshotJson, OffsetDateTime resumeUntil) {}
