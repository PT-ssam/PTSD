package com.ptssam.backendapi.domain.projects.service;

import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.Arguments;
import org.junit.jupiter.params.provider.MethodSource;
import org.springframework.http.HttpStatus;
import org.springframework.util.unit.DataSize;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Mono;
import reactor.core.scheduler.Schedulers;
import reactor.test.StepVerifier;

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.time.Duration;
import java.util.HexFormat;
import java.util.stream.Stream;

import static org.assertj.core.api.Assertions.assertThat;

@DisplayName("[공통] 업로드 파일 검사 · PDF·크기·내용 해시")
class DocumentFileInspectorTest {
    private static final Duration TIMEOUT = Duration.ofSeconds(5);

    @TempDir
    Path directory;

    @Test
    @DisplayName("버퍼보다 큰 PDF → 헤더부터 마지막 바이트까지 해시 계산·임시 파일 유지")
    void hashesTheEntireFileWithoutDeletingIt() throws Exception {
        byte[] content = ("%PDF-1.7\n" + "본문".repeat(5000)).getBytes(StandardCharsets.UTF_8);
        Path path = Files.write(directory.resolve("upload.bin"), content);
        String expected = HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(content));
        var inspector = new DocumentFileInspector(DataSize.ofBytes(content.length));

        // inspect 호출부터 논블로킹 스레드에서 실행해 블로킹 여부 확인
        StepVerifier.create(Mono.defer(() -> inspector.inspect(path)).subscribeOn(Schedulers.parallel()))
                .assertNext(file -> {
                    assertThat(file.size()).isEqualTo(content.length);
                    assertThat(file.sha256()).isEqualTo(expected);
                })
                .expectComplete().verify(TIMEOUT);
        assertThat(Files.exists(path)).isTrue();
    }

    @ParameterizedTest(name = "{index}. {0}")
    @MethodSource("invalidFiles")
    @DisplayName("기존 PDF 검사 조건 위반 → 상태 코드·오류 메시지 유지")
    void rejectsInvalidFiles(String caseName, String content, long maxBytes,
                             HttpStatus status, String reason) throws Exception {
        Path path = Files.writeString(directory.resolve("upload.pdf"), content, StandardCharsets.UTF_8);
        var inspector = new DocumentFileInspector(DataSize.ofBytes(maxBytes));

        StepVerifier.create(Mono.defer(() -> inspector.inspect(path)).subscribeOn(Schedulers.parallel()))
                .expectErrorSatisfies(error -> {
                    assertThat(error).isInstanceOf(ResponseStatusException.class);
                    var response = (ResponseStatusException) error;
                    assertThat(response.getStatusCode()).isEqualTo(status);
                    assertThat(response.getReason()).isEqualTo(reason);
                })
                .verify(TIMEOUT);
    }

    static Stream<Arguments> invalidFiles() {
        return Stream.of(
                Arguments.of("빈 파일", "", 10L, HttpStatus.UNSUPPORTED_MEDIA_TYPE,
                        "PDF 파일만 업로드할 수 있습니다."),
                Arguments.of("잘린 PDF 시그니처", "%PDF", 10L, HttpStatus.UNSUPPORTED_MEDIA_TYPE,
                        "PDF 파일만 업로드할 수 있습니다."),
                Arguments.of("PDF 확장자를 가진 일반 텍스트", "hello", 10L, HttpStatus.UNSUPPORTED_MEDIA_TYPE,
                        "PDF 파일만 업로드할 수 있습니다."),
                Arguments.of("최대 크기 초과", "%PDF-1.7", 7L, HttpStatus.CONTENT_TOO_LARGE,
                        "파일 크기 제한을 초과했습니다."));
    }
}
