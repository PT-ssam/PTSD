package com.ptssam.backendapi.domain.projects.dto;

import com.ptssam.backendapi.domain.projects.entity.DocumentJobStatus;

import java.util.regex.Pattern;

public record DocumentJobResult(DocumentJobStatus status, String errorCode) {
    private static final Pattern ERROR_CODE =
            Pattern.compile("[A-Z][A-Z0-9_]{0,63}");

    public boolean validTerminalResult() {
        return switch (status) {
            case SUCCEEDED -> errorCode == null;
            case FAILED -> errorCode != null && ERROR_CODE.matcher(errorCode).matches();
            case null, default -> false;
        };
    }
}
