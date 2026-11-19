package com.ptssam.backendapi.domain.projects.dto;

import com.fasterxml.jackson.annotation.JsonCreator;
import tools.jackson.databind.JsonNode;

import java.time.OffsetDateTime;
import java.util.Set;

public record UpdateProjectRequest(String title, boolean hasPresentationAt, OffsetDateTime presentationAt) {
    private static final Set<String> FIELDS = Set.of("title", "presentationAt");

    // PATCH에서는 날짜를 생략하면 유지하고, 명시적으로 null을 보내면 해제한다.
    @JsonCreator(mode = JsonCreator.Mode.DELEGATING)
    public static UpdateProjectRequest fromJson(JsonNode body) {
        if (!body.isObject() || body.isEmpty() || !FIELDS.containsAll(body.propertyNames())) {
            throw new IllegalArgumentException("수정할 프로젝트 항목을 확인해 주세요.");
        }
        JsonNode title = body.get("title");
        if (title != null && (!title.isString() || title.asString().isBlank()
                || title.asString().length() > 255)) {
            throw new IllegalArgumentException("프로젝트 제목은 공백이 아닌 255자 이내 문자열이어야 합니다.");
        }
        if (title != null && title.asString().indexOf('\0') >= 0) {
            throw new IllegalArgumentException("프로젝트 제목에 널 문자를 사용할 수 없습니다.");
        }
        JsonNode date = body.get("presentationAt");
        if (date != null && !date.isNull() && !date.isString()) {
            throw new IllegalArgumentException("발표 예정일은 시간대를 포함한 날짜여야 합니다.");
        }
        OffsetDateTime presentationAt = date == null || date.isNull() ? null : OffsetDateTime.parse(date.asString());
        return new UpdateProjectRequest(title == null ? null : title.asString().strip(), date != null, presentationAt);
    }
}
