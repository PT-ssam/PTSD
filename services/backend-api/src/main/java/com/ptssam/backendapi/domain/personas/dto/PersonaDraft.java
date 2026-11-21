package com.ptssam.backendapi.domain.personas.dto;

import tools.jackson.core.JsonParser;
import tools.jackson.core.JsonToken;
import tools.jackson.databind.DeserializationContext;
import tools.jackson.databind.ValueDeserializer;
import tools.jackson.databind.annotation.JsonDeserialize;

public record PersonaDraft(
        String name,
        @JsonDeserialize(using = IdReader.class) long positionId,
        @JsonDeserialize(using = IdReader.class) long fieldId,
        @JsonDeserialize(using = IdReader.class) Long specialtyId,
        @JsonDeserialize(using = IdReader.class) long genderId,
        @JsonDeserialize(using = IdReader.class) long affinityId
) {
    // 소수·지수 표기가 다른 선택지의 정수 ID로 잘려 저장되지 않게 한다.
    public static final class IdReader extends ValueDeserializer<Long> {
        @Override
        public Long deserialize(JsonParser parser, DeserializationContext context) {
            if (!parser.hasToken(JsonToken.VALUE_NUMBER_INT) && !parser.hasToken(JsonToken.VALUE_STRING)) {
                return context.reportInputMismatch(Long.class, "페르소나 선택지 ID는 정수여야 합니다.");
            }
            if (parser.hasToken(JsonToken.VALUE_STRING) && parser.getString().isBlank()) {
                return context.reportInputMismatch(Long.class, "페르소나 선택지 ID에 빈 문자열을 사용할 수 없습니다.");
            }
            return context.readValue(parser, Long.class);
        }
    }
}
