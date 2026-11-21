package com.ptssam.backendapi.global.jackson;

import tools.jackson.core.JsonParser;
import tools.jackson.core.JsonToken;
import tools.jackson.databind.DeserializationContext;
import tools.jackson.databind.ValueDeserializer;

public class LongIdDeserializer extends ValueDeserializer<Long> {
    private final boolean rejectPadding;

    public LongIdDeserializer() {
        this(false);
    }

    private LongIdDeserializer(boolean rejectPadding) {
        this.rejectPadding = rejectPadding;
    }

    @Override
    public Long deserialize(JsonParser parser, DeserializationContext context) {
        if (parser.hasToken(JsonToken.VALUE_STRING)) {
            String value = parser.getString();
            if (value.isBlank()) {
                return context.reportInputMismatch(Long.class, "ID에 빈 문자열을 사용할 수 없습니다.");
            }
            if (rejectPadding && !value.equals(value.strip())) {
                return context.reportInputMismatch(Long.class, "ID에 공백을 사용할 수 없습니다.");
            }
        } else if (!parser.hasToken(JsonToken.VALUE_NUMBER_INT)) {
            return context.reportInputMismatch(Long.class, "ID는 정수여야 합니다.");
        }
        return context.readValue(parser, Long.class);
    }

    public static final class WithoutPadding extends LongIdDeserializer {
        public WithoutPadding() {
            super(true);
        }
    }
}
