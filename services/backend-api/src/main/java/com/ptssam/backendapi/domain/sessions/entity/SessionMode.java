package com.ptssam.backendapi.domain.sessions.entity;

import com.fasterxml.jackson.annotation.JsonCreator;

public enum SessionMode {
    PRACTICE, REAL;

    @JsonCreator
    public static SessionMode fromValue(String value) {
        return valueOf(value);
    }
}
