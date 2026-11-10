package com.ptssam.backendapi.domain.projects.service;

import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.junit.jupiter.params.provider.ValueSource;

import java.net.URI;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatIllegalArgumentException;

class DocumentJobDispatcherUrlTest {
    @ParameterizedTest
    @CsvSource({
            "ws://ai:5001/internal/ws/sessions, http://ai:5001",
            "wss://ai.example.com/internal/ws/sessions?ticket=ws, https://ai.example.com",
            "wss://[::1]:8443/internal/ws/sessions, https://[::1]:8443"
    })
    void usesOnlyTheWebSocketOrigin(String input, String expected) {
        assertThat(DocumentJobDispatcher.toHttpBaseUrl(URI.create(input))).isEqualTo(expected);
    }

    @ParameterizedTest
    @ValueSource(strings = {"http://ai", "/internal/ws/sessions", "ws://ai:0", "ws://ai:65536"})
    void rejectsInvalidWebSocketOrigins(String input) {
        assertThatIllegalArgumentException().isThrownBy(() -> DocumentJobDispatcher.toHttpBaseUrl(URI.create(input)))
                .withMessageContaining("app.ws.ai-url");
    }
}
