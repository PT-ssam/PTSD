package com.ptssam.backendapi.global.config;

import org.springframework.context.annotation.Configuration;
import org.springframework.core.env.Environment;
import org.springframework.util.Assert;

@Configuration(proxyBeanMethods = false)
public class FileEmbeddingIndexConfiguration {
    public static final String ENABLED_PROPERTY = "app.file-embedding.index.enabled";

    private final boolean enabled;

    public FileEmbeddingIndexConfiguration(Environment environment) {
        String value = environment.getProperty(ENABLED_PROPERTY, "false");
        // 워커의 ConditionalOnProperty와 같은 true/false 표기만 받는다.
        Assert.state("true".equalsIgnoreCase(value) || "false".equalsIgnoreCase(value),
                "FILE_EMBEDDING_INDEX_ENABLED는 true 또는 false여야 합니다.");
        enabled = "true".equalsIgnoreCase(value);
        Assert.state(!enabled || "true".equalsIgnoreCase(environment.getProperty("aws.s3.enabled")),
                "청크 적재(FILE_EMBEDDING_INDEX_ENABLED)를 켜려면 S3_ENABLED=true가 필요합니다.");
    }

    public boolean enabled() {
        return enabled;
    }
}
