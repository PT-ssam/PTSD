package com.ptssam.backendapi.global.config;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

@Component
public class FileStoragePaths {
    private final String prefix;

    public FileStoragePaths(@Value("${aws.s3.versioned-storage-enabled:false}") boolean enabled,
                            @Value("${aws.s3.storage-prefix:}") String configuredPrefix) {
        if (enabled && !configuredPrefix.matches("[a-z0-9-]+/[0-9]{4}[.][0-9]{2}[.][0-9]{2}")) {
            throw new IllegalArgumentException("S3 경로 설정은 환경/YYYY.MM.DD 형식이어야 합니다.");
        }
        prefix = enabled ? configuredPrefix : "";
    }

    public String prefix() {
        return prefix;
    }
}
