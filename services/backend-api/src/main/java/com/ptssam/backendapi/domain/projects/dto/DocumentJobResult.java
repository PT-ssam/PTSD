package com.ptssam.backendapi.domain.projects.dto;

import com.ptssam.backendapi.domain.projects.entity.DocumentJobStatus;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Pattern;

public record DocumentJobResult(
        @NotNull DocumentJobStatus status,
        @Pattern(regexp = "[A-Z][A-Z0-9_]{0,63}") String errorCode
) {}
