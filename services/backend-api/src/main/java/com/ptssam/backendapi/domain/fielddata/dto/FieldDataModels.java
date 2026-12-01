package com.ptssam.backendapi.domain.fielddata.dto;

import com.ptssam.backendapi.domain.fielddata.entity.FieldQuestionSource;
import com.ptssam.backendapi.global.jackson.LongIdDeserializer;
import jakarta.validation.Valid;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotEmpty;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Positive;
import jakarta.validation.constraints.Size;
import tools.jackson.databind.annotation.JsonDeserialize;

import java.time.LocalDate;
import java.time.OffsetDateTime;
import java.util.List;

public final class FieldDataModels {
    private FieldDataModels() {}

    public record CreateRequest(
            @NotBlank @Size(max = 100) String title,
            @Positive @JsonDeserialize(using = LongIdDeserializer.WithoutPadding.class) Long sourceProjectId,
            @NotEmpty @Size(max = 24) List<@NotNull @Valid QaInput> qaItems
    ) {}

    public record QaInput(
            @NotNull @Positive @JsonDeserialize(using = LongIdDeserializer.WithoutPadding.class) Long personaFieldId,
            @NotBlank @Size(max = 1500) String question,
            @Size(max = 3000) String answer,
            @NotNull FieldQuestionSource sourceType,
            LocalDate askedAt
    ) {}

    public record Summary(String fieldDataId, String title, String sourceProjectId, OffsetDateTime createdAt,
                          long questionCount, List<String> personaFieldIds) {}
    public record Detail(Summary summary, List<QaItem> qaItems) {}
    public record QaItem(String fieldQuestionId, String personaFieldId, String fieldCode, String question,
                         String answer, FieldQuestionSource sourceType, LocalDate askedAt) {}
}
