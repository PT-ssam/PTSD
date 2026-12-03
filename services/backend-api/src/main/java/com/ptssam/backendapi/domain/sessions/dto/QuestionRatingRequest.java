package com.ptssam.backendapi.domain.sessions.dto;

import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Pattern;

public record QuestionRatingRequest(
        @NotNull(message = "평가 값을 입력해 주세요.")
        @Pattern(regexp = "LIKE|DISLIKE", message = "평가 값은 LIKE 또는 DISLIKE여야 합니다.") String rating) {}
