package com.ptssam.backendapi.domain.projects.dto;

import com.fasterxml.jackson.annotation.JsonCreator;
import com.fasterxml.jackson.annotation.JsonProperty;
import com.ptssam.backendapi.domain.projects.entity.DocumentJobStatus;

import java.util.regex.Pattern;

public record DocumentJobResult(DocumentJobStatus status, String errorCode) {
    private static final Pattern ERROR_CODE =
            Pattern.compile("[A-Z][A-Z0-9_]{0,63}");

    // 워커는 상태 이름을 보낸다. enum 선언 순서가 외부 상태값으로 쓰이지 않게 한다.
    @JsonCreator(mode = JsonCreator.Mode.PROPERTIES)
    public static DocumentJobResult fromJson(@JsonProperty("status") String status,
                                             @JsonProperty("errorCode") String errorCode) {
        return new DocumentJobResult(status == null ? null : DocumentJobStatus.valueOf(status), errorCode);
    }

    public boolean validTerminalResult() {
        return switch (status) {
            case SUCCEEDED -> errorCode == null;
            case FAILED -> errorCode != null && ERROR_CODE.matcher(errorCode).matches();
            case null, default -> false;
        };
    }
}
