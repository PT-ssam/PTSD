package com.ptssam.backendapi.global.util;

import java.util.UUID;

public final class UuidGenerator {
    private UuidGenerator() {}

    public static String newString() {
        return UUID.randomUUID().toString();
    }
}
