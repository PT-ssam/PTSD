package com.ptssam.backendapi.domain.projects.service;

import com.ptssam.backendapi.domain.projects.dto.InspectedFile;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.util.unit.DataSize;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Mono;
import reactor.core.scheduler.Schedulers;

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.DigestInputStream;
import java.security.MessageDigest;
import java.util.Arrays;
import java.util.HexFormat;

@Component
public class DocumentFileInspector {
    private final long maxBytes;

    public DocumentFileInspector(
            @Value("${spring.webflux.multipart.max-disk-usage-per-part}") DataSize maxSize) {
        this.maxBytes = maxSize.toBytes();
    }

    // 파일 용량·형식 검사 및 중복 확인용 SHA-256 계산
    // TODO: PDF 외 HWP, HWPX, DOC, DOCX, MD, TXT 형식 검사 추가
    public Mono<InspectedFile> inspect(Path path) {
        return Mono.fromCallable(() -> {
            long size = Files.size(path);
            if (size > maxBytes) {
                throw new ResponseStatusException(
                        HttpStatus.CONTENT_TOO_LARGE, "파일 크기 제한을 초과했습니다.");
            }

            MessageDigest digest = MessageDigest.getInstance("SHA-256");
            try (var input = new DigestInputStream(Files.newInputStream(path), digest)) {
                byte[] signature = "%PDF-".getBytes(StandardCharsets.US_ASCII);
                if (!Arrays.equals(input.readNBytes(signature.length), signature)) {
                    throw new ResponseStatusException(
                            HttpStatus.UNSUPPORTED_MEDIA_TYPE, "PDF 파일만 업로드할 수 있습니다.");
                }

                byte[] buffer = new byte[8192];
                while (input.read(buffer) != -1) {
                    // DigestInputStream이 읽은 바이트를 SHA-256 계산에 반영한다.
                }
            }

            return new InspectedFile(size, HexFormat.of().formatHex(digest.digest()));
        }).subscribeOn(Schedulers.boundedElastic());
    }
}
