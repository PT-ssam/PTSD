package com.ptssam.backendapi.domain.sessions.dto;

import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Pattern;

public record QuestionRatingRequest(
        @NotNull(message = "평가 값을 입력해 주세요.")
        @Pattern(regexp = "LIKE|DISLIKE", message = "평가 값은 LIKE 또는 DISLIKE여야 합니다.") String rating,
        @Pattern(regexp = "[^\\x00]*", message = "평가 이유에는 NUL 문자를 사용할 수 없습니다.") String reason) {}
