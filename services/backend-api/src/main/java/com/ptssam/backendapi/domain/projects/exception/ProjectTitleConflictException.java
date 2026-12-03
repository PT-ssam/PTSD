package com.ptssam.backendapi.domain.projects.exception;

public class ProjectTitleConflictException extends RuntimeException {
    public ProjectTitleConflictException() {}

    public ProjectTitleConflictException(Throwable cause) {
        super(cause);
    }
}
