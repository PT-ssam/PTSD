package com.ptssam.backendapi.global.web;

public final class ApiPaths {
    public static final String INTERNAL = "/internal";
    public static final String DOCUMENT_JOB_RESULT = "/document-jobs/{jobId}/result";
    public static final String INTERNAL_DOCUMENT_JOB_RESULT = INTERNAL + DOCUMENT_JOB_RESULT;

    private ApiPaths() {}
}
