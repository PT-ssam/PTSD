package com.ptssam.backendapi.domain.sessions.dto;

import com.ptssam.backendapi.domain.sessions.entity.SessionMode;
import com.ptssam.backendapi.global.jackson.LongIdDeserializer;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Positive;
import tools.jackson.databind.annotation.JsonDeserialize;

import java.util.List;

public record CreateSessionRequest(
        @NotNull(message = "프로젝트 ID는 필수입니다.")
        @Positive(message = "프로젝트 ID는 양수여야 합니다.")
        @JsonDeserialize(using = LongIdDeserializer.WithoutPadding.class) Long projectId,
        SessionMode mode,
        @Positive(message = "페르소나 구성 ID는 양수여야 합니다.")
        @JsonDeserialize(using = LongIdDeserializer.WithoutPadding.class) Long personaSetId,
        @Positive(message = "이전 회차 ID는 양수여야 합니다.")
        @JsonDeserialize(using = LongIdDeserializer.WithoutPadding.class) Long sourceSessionId,
        @JsonDeserialize(contentUsing = LongIdDeserializer.WithoutPadding.class) List<Long> participantPersonaIds
) {
    public CreateSessionRequest {
        // 기존 FE와 mock은 projectId만 보낸다.
        if (mode == null) mode = SessionMode.PRACTICE;
    }
}
