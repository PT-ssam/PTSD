package com.ptssam.backendapi.domain.projects.dto;

import com.ptssam.backendapi.global.jackson.LongIdDeserializer;
import jakarta.validation.constraints.NotEmpty;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Positive;
import tools.jackson.databind.annotation.JsonDeserialize;

import java.util.List;

public record RepairProjectFilesRequest(
        @NotNull @Positive @JsonDeserialize(using = LongIdDeserializer.WithoutPadding.class) Long analysisAttempt,
        @NotEmpty @JsonDeserialize(contentUsing = LongIdDeserializer.WithoutPadding.class)
        List<@NotNull @Positive Long> fileIds
) {}
