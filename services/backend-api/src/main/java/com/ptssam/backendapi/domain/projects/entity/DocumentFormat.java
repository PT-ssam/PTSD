package com.ptssam.backendapi.domain.projects.entity;

import lombok.Getter;
import lombok.RequiredArgsConstructor;
import org.springframework.http.HttpStatus;
import org.springframework.web.server.ResponseStatusException;

import java.util.Locale;

@Getter
@RequiredArgsConstructor
public enum DocumentFormat {
    PDF("application/pdf"),
    HWP("application/x-hwp"),
    HWPX("application/hwp+zip"),
    DOC("application/msword"),
    DOCX("application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    PPT("application/vnd.ms-powerpoint"),
    PPTX("application/vnd.openxmlformats-officedocument.presentationml.presentation"),
    XLSX("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    MD("text/markdown; charset=UTF-8"),
    TXT("text/plain; charset=UTF-8");

    private final String contentType;

    public String extension() {
        return name().toLowerCase(Locale.ROOT);
    }

    public static DocumentFormat fromFilename(String filename) {
        int dot = filename.lastIndexOf('.');
        try {
            if (dot <= 0) throw new IllegalArgumentException();
            return valueOf(filename.substring(dot + 1).toUpperCase(Locale.ROOT));
        } catch (IllegalArgumentException error) {
            throw new ResponseStatusException(HttpStatus.UNSUPPORTED_MEDIA_TYPE,
                    "PDF, HWP, HWPX, DOC, DOCX, PPT, PPTX, XLSX, MD, TXT 파일만 업로드할 수 있습니다.");
        }
    }
}
