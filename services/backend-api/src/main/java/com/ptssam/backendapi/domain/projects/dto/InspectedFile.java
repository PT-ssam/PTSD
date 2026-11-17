package com.ptssam.backendapi.domain.projects.dto;

import com.ptssam.backendapi.domain.projects.entity.DocumentFormat;

// 파일 검사 결과. 형식은 저장 확장자·Content-Type에, 해시는 업로드 중복 판정에 사용한다.
public record InspectedFile(long size, String sha256, DocumentFormat format) {}
