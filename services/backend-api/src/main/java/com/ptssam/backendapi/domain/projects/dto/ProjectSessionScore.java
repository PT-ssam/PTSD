package com.ptssam.backendapi.domain.projects.dto;

import com.ptssam.backendapi.domain.sessions.entity.SessionMode;

import java.math.BigDecimal;

// 대시보드·누적 보고서용 평가 완료 회차 한 줄: 회차 정보 + 보고서 요약 점수.
// 지표는 보고서 summary의 숫자 값만 읽고, 숫자가 아니면(해당 없음) null이다.
public record ProjectSessionScore(
        String sessionId, SessionMode mode, long roundNumber,
        String startedAt, String endedAt, String completedAt,
        ProjectSearchResponse.Metrics metrics, BigDecimal average,
        Long durationMs, Integer questionCount, Integer followupCount, BigDecimal rfpScore
) {}
