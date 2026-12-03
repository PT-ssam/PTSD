package com.ptssam.backendapi.domain.fielddata.dto;

import com.ptssam.backendapi.domain.fielddata.entity.FieldQuestionSource;
import com.ptssam.backendapi.global.jackson.LongIdDeserializer;
import jakarta.validation.Valid;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotEmpty;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Positive;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.annotation.JsonDeserialize;

import java.time.LocalDate;
import java.time.OffsetDateTime;
import java.util.List;

public final class FieldDataModels {
    private FieldDataModels() {}

    private static final String RESULTS = "WIN|LOSE|UNKNOWN";

    public record CreateRequest(
            @NotBlank @Size(max = 100) String title,
            @Positive @JsonDeserialize(using = LongIdDeserializer.WithoutPadding.class) Long sourceProjectId,
            @NotEmpty @Size(max = 24) List<@NotNull @Valid QaInput> qaItems,
            @Pattern(regexp = RESULTS, message = "제안 결과는 WIN, LOSE, UNKNOWN 중 하나여야 합니다.") String result
    ) {}

    public record QaInput(
            @NotNull(message = "심사 분야를 선택해 주세요.")
            @Positive(message = "심사 분야 ID는 양수여야 합니다.")
            @JsonDeserialize(using = LongIdDeserializer.WithoutPadding.class) Long personaFieldId,
            @NotBlank(message = "질문을 입력해 주세요.")
            @Size(max = 1500, message = "질문은 1500자 이하여야 합니다.") String question,
            @Size(max = 3000, message = "답변은 3000자 이하여야 합니다.") String answer,
            @NotNull(message = "질문 출처를 선택해 주세요.") FieldQuestionSource sourceType,
            LocalDate askedAt
    ) {}

    public record UpdateRequest(
            @Size(max = 100, message = "현장데이터 이름은 100자 이하여야 합니다.") String title,
            @Pattern(regexp = RESULTS, message = "제안 결과는 WIN, LOSE, UNKNOWN 중 하나여야 합니다.") String result
    ) {}

    public record QaUpdateRequest(
            @Positive(message = "심사 분야 ID는 양수여야 합니다.")
            @JsonDeserialize(using = LongIdDeserializer.WithoutPadding.class) Long personaFieldId,
            @Size(max = 1500, message = "질문은 1500자 이하여야 합니다.") String question,
            JsonNode answer
    ) {}

    public record TrashItem(String fieldDataId, String title, OffsetDateTime deletedAt, long qaCount) {}

    public record Summary(String fieldDataId, String title, String sourceProjectId, OffsetDateTime createdAt,
                          long questionCount, List<String> personaFieldIds, String result) {}
    public record Detail(Summary summary, List<QaItem> qaItems, long linkedPersonaCount) {}
    public record QaItem(String fieldQuestionId, String personaFieldId, String fieldCode, String question,
                         String answer, FieldQuestionSource sourceType, LocalDate askedAt) {}

    public record SearchRequest(
            @NotNull(message = "작업 시도 번호가 필요합니다.")
            @Positive(message = "작업 시도 번호는 양수여야 합니다.") Integer attemptNo,
            @NotNull(message = "심사위원 ID가 필요합니다.")
            @Positive(message = "심사위원 ID는 양수여야 합니다.")
            @JsonDeserialize(using = LongIdDeserializer.WithoutPadding.class) Long personaId,
            @NotBlank(message = "임베딩 모델이 필요합니다.") String model,
            List<Float> queryEmbedding
    ) {}

    public record SearchMatch(String fieldQuestionId, String fieldDataId, String projectId, String fieldCode,
                              String text, String answer, FieldQuestionSource sourceType, LocalDate askedAt,
                              boolean sameProject, double score) {}

    public record SearchResponse(List<SearchMatch> items) {}
}
