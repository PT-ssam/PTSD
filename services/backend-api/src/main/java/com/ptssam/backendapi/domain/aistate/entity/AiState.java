package com.ptssam.backendapi.domain.aistate.entity;

import java.time.OffsetDateTime;
import tools.jackson.databind.JsonNode;

// AI 상태 문서 한 건. body 는 AI 가 정한 JSON 그대로다.
public record AiState(String namespace, String key, String tag, JsonNode body, long version, OffsetDateTime updatedAt) {
}
