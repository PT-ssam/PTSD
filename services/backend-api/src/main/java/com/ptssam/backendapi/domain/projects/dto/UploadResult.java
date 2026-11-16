package com.ptssam.backendapi.domain.projects.dto;

public record UploadResult(
        ProjectFileResponse file, boolean created
) {}