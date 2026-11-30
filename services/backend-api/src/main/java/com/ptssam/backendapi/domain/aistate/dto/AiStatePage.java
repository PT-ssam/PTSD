package com.ptssam.backendapi.domain.aistate.dto;

import com.ptssam.backendapi.domain.aistate.entity.AiState;
import java.util.List;

// next 는 다음 페이지의 after 값(마지막 key). 더 없으면 null.
public record AiStatePage(List<AiState> items, String next) {
}
