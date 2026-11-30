package com.ptssam.backendapi.domain.projects.service;

import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Named;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.Arguments;
import org.junit.jupiter.params.provider.MethodSource;

import java.net.URI;
import java.util.stream.Stream;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatIllegalArgumentException;

@DisplayName("[공통] 문서 분석 · AI 요청 주소 변환")
class DocumentJobDispatcherUrlTest {
    @DisplayName("WebSocket 주소 → HTTP 스킴·호스트·포트만 사용")
    @ParameterizedTest(name = "{index}. {0}")
    @MethodSource("com.ptssam.backendapi.domain.projects.service.DocumentJobDispatcherUrlTest#validOriginCases")
    void usesOnlyTheWebSocketOrigin(String input, String expected) {
        assertThat(DocumentJobDispatcher.toHttpBaseUrl(URI.create(input))).isEqualTo(expected);
    }

    @DisplayName("잘못된 WebSocket 주소 → 설정 오류 반환")
    @ParameterizedTest(name = "{index}. {0}")
    @MethodSource("com.ptssam.backendapi.domain.projects.service.DocumentJobDispatcherUrlTest#invalidOriginCases")
    void rejectsInvalidWebSocketOrigins(String input) {
        assertThatIllegalArgumentException().isThrownBy(() -> DocumentJobDispatcher.toHttpBaseUrl(URI.create(input)))
                .withMessageContaining("app.ws.ai-url");
    }

    static Stream<Arguments> validOriginCases() {
        return Stream.of(
                Arguments.of(Named.of("WS 주소", "ws://ai:5001/internal/ws/sessions"), "http://ai:5001"),
                Arguments.of(Named.of("WSS 주소·쿼리 제거", "wss://ai.example.com/internal/ws/sessions?ticket=ws"), "https://ai.example.com"),
                Arguments.of(Named.of("IPv6 주소", "wss://[::1]:8443/internal/ws/sessions"), "https://[::1]:8443"));
    }

    static Stream<Named<String>> invalidOriginCases() {
        return Stream.of(
                Named.of("HTTP 스킴", "http://ai"),
                Named.of("호스트 누락", "/internal/ws/sessions"),
                Named.of("포트 0", "ws://ai:0"),
                Named.of("포트 범위 초과", "ws://ai:65536"));
    }
}
