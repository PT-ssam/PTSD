package com.ptssam.backendapi.global.config;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

@Component
public class ProjectAnalysisRetryConfiguration {
    private final boolean enabled;

    public ProjectAnalysisRetryConfiguration(@Value("${app.project-analysis.retry.enabled:false}") boolean enabled) {
        this.enabled = enabled;
    }

    public boolean enabled() {
        return enabled;
    }
}
