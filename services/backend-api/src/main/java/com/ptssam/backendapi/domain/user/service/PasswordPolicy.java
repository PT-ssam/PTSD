package com.ptssam.backendapi.domain.user.service;

import java.nio.charset.StandardCharsets;

public final class PasswordPolicy {

    // Bcrypt에서 처리가능한 최대 바이트 수
    private static final int BCRYPT_MAX_BYTES = 72;

    private PasswordPolicy(){

    }

    public static boolean exceedsBcryptLimit(String password) {
        return password.getBytes(StandardCharsets.UTF_8).length > BCRYPT_MAX_BYTES;
    }
}
