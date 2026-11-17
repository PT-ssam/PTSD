package com.ptssam.backendapi.domain.projects.dto;

// 파일 검사를 통과한 크기와 전체 내용 해시. 업로드 중복 판정에 사용한다.
public record InspectedFile(long size, String sha256) {}
