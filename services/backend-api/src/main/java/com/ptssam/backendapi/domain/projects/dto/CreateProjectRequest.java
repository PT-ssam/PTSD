package com.ptssam.backendapi.domain.projects.dto;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Size;

import java.time.OffsetDateTime;

public record CreateProjectRequest (
        @NotBlank(message = "프로젝트 제목은 필수입니다.")
        @Size(max = 255, message = "프로젝트 제목은 255자 이내여야 합니다.")
        String title,
        OffsetDateTime presentationAt
){ }
