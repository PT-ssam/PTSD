package com.ptssam.backendapi.domain.sessions.entity;

import com.fasterxml.jackson.annotation.JsonCreator;

public enum SessionMode {
    PRACTICE, REAL;

    public static final int MIN_REAL_PARTICIPANTS = 5;

    @JsonCreator
    public static SessionMode fromValue(String value) {
        return valueOf(value);
    }
}
