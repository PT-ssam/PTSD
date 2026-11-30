package com.ptssam.backendapi.domain.aistate.dto;

import tools.jackson.databind.JsonNode;

/**
 * expectedVersion: null 이면 무조건 덮어쓴다. 0 이면 없을 때만 만든다. n 이면 현재 버전이 n 일 때만 바꾼다.
 * 조건이 맞지 않으면 409.
 */
public record AiStatePutRequest(String tag, JsonNode body, Long expectedVersion) {
}
