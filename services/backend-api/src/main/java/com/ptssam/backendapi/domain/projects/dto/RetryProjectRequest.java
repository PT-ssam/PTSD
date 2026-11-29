package com.ptssam.backendapi.domain.projects.dto;

import com.ptssam.backendapi.global.jackson.LongIdDeserializer;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Positive;
import tools.jackson.databind.annotation.JsonDeserialize;

public record RetryProjectRequest(
        @NotNull @Positive @JsonDeserialize(using = LongIdDeserializer.WithoutPadding.class) Long analysisAttempt
) {}
