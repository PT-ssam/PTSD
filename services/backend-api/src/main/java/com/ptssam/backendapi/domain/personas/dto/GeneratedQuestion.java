package com.ptssam.backendapi.domain.personas.dto;

import com.fasterxml.jackson.annotation.JsonCreator;
import com.fasterxml.jackson.annotation.JsonValue;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.node.JsonNodeFactory;
import tools.jackson.databind.node.ObjectNode;

public record GeneratedQuestion(String text, int priority, ObjectNode metadata) {
    @JsonCreator(mode = JsonCreator.Mode.DELEGATING)
    public static GeneratedQuestion fromJson(JsonNode value) {
        if (value.isString()) {
            return fromLegacyText(value.asString());
        }
        if (!(value instanceof ObjectNode object)) {
            throw new IllegalArgumentException("질문은 문자열 또는 JSON 객체여야 합니다.");
        }

        var text = object.path("text");
        var priority = object.path("priority");
        if (!text.isString() || !priority.isIntegralNumber() || !priority.canConvertToInt()) {
            throw new IllegalArgumentException("질문에 문자열 text와 정수 priority가 필요합니다.");
        }

        var metadata = object.deepCopy();
        metadata.remove("text");
        metadata.remove("priority");
        return new GeneratedQuestion(text.asString(), priority.asInt(), metadata);
    }

    public static GeneratedQuestion fromLegacyText(String text) {
        return new GeneratedQuestion(text, 1, JsonNodeFactory.instance.objectNode());
    }

    @JsonValue
    public ObjectNode toJson() {
        return metadata.deepCopy().put("text", text).put("priority", priority);
    }
}
