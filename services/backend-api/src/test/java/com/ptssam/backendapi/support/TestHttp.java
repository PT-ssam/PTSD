package com.ptssam.backendapi.support;

import org.springframework.test.web.reactive.server.WebTestClient;

import java.time.Duration;

public final class TestHttp {

    private TestHttp() {}

    public static String baseUrl(int port) {
        return "http://127.0.0.1:" + port;
    }

    public static WebTestClient client(int port) {
        return builder(port).build();
    }

    public static WebTestClient client(int port, Duration timeout) {
        return builder(port).responseTimeout(timeout).build();
    }

    private static WebTestClient.Builder builder(int port) {
        return WebTestClient.bindToServer().baseUrl(baseUrl(port));
    }
}
