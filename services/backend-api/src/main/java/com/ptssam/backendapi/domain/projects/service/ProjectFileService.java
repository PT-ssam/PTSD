package com.ptssam.backendapi.domain.projects.service;


import com.ptssam.backendapi.domain.projects.dto.Pdf;
import com.ptssam.backendapi.domain.projects.dto.ProjectFileResponse;
import com.ptssam.backendapi.domain.projects.dto.UploadResult;
import com.ptssam.backendapi.domain.projects.entity.ProjectFileType;
import com.ptssam.backendapi.domain.projects.entity.ProjectStatus;
import com.ptssam.backendapi.domain.projects.repository.ProjectFileRepository;
import com.ptssam.backendapi.global.config.S3ClientConfiguration;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.http.HttpStatus;
import org.springframework.http.codec.multipart.FilePart;
import org.springframework.stereotype.Service;
import org.springframework.util.StringUtils;
import org.springframework.util.unit.DataSize;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Mono;
import reactor.core.scheduler.Schedulers;
import software.amazon.awssdk.core.async.AsyncRequestBody;
import software.amazon.awssdk.services.s3.S3AsyncClient;
import software.amazon.awssdk.services.s3.model.PutObjectRequest;

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.DigestInputStream;
import java.security.MessageDigest;
import java.util.Arrays;
import java.util.HexFormat;

@Slf4j
@Service
@ConditionalOnProperty(prefix = "aws.s3", name = "enabled", havingValue = "true")
public class ProjectFileService {
    private final ProjectFileRepository repository;
    private final S3AsyncClient s3;
    private final String bucket;
    private final long maxBytes;

    public ProjectFileService(
            ProjectFileRepository repository,
            S3AsyncClient s3,
            S3ClientConfiguration.S3Properties properties,
            @Value("${spring.webflux.multipart.max-disk-usage-per-part}") DataSize maxSize) {
        this.repository = repository;
        this.s3 = s3;
        this.bucket = properties.bucket();
        this.maxBytes = maxSize.toBytes();
    }


    // UPLOADING 상태인 내 프로젝트의 PDF를 검증하고 S3에 저장한다.
    public Mono<UploadResult> upload(long userId, long projectId, ProjectFileType type, FilePart file) {
        String originalName = StringUtils.getFilename(file.filename().replace('\\', '/'));
        if (originalName == null || originalName.isBlank() || originalName.length() > 255) {
            return Mono.error(new ResponseStatusException(
                    HttpStatus.BAD_REQUEST, "파일 이름을 확인해 주세요."));
        }

        return repository.findOwnedStatus(projectId, userId)
                .switchIfEmpty(Mono.error(new ResponseStatusException(
                        HttpStatus.NOT_FOUND, "프로젝트를 찾을 수 없습니다.")))
                .filter(ProjectStatus.UPLOADING.name()::equals)
                .switchIfEmpty(Mono.error(new ResponseStatusException(
                        HttpStatus.CONFLICT, "파일을 등록할 수 없는 프로젝트입니다.")))
                .then(Mono.usingWhen(
                        Mono.fromCallable(() -> Files.createTempFile("ptssam-upload-", ".pdf"))
                                .subscribeOn(Schedulers.boundedElastic()),
                        path -> file.transferTo(path)
                                .then(inspect(path))
                                .flatMap(pdf -> store(path, userId, projectId, type, originalName, pdf)),
                        this::deleteTemp,
                        (path, error) -> deleteTemp(path),
                        this::deleteTemp));
    }

    // 파일 크기와 PDF 시그니처를 검사하고, 재시도에서 같은 파일을 식별할 해시를 계산한다.
    private Mono<Pdf> inspect(Path path) {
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

            return new Pdf(size, HexFormat.of().formatHex(digest.digest()));
        }).subscribeOn(Schedulers.boundedElastic());
    }

    // 문서 종류별로 파일을 등록하고, S3 저장이 끝나면 UPLOADED로 바꾼다.
    private Mono<UploadResult> store(
            Path path, long userId, long projectId, ProjectFileType type, String name, Pdf pdf) {
        // 같은 파일을 재전송하면 동일한 S3 키와 DB 행을 사용한다.
        String key = "projects/" + projectId + "/" + type.name() + "/" + pdf.sha256() + ".pdf";

        return repository.reserve(projectId, userId, type, name, key, pdf.size())
                .switchIfEmpty(Mono.error(new ResponseStatusException(
                        HttpStatus.CONFLICT, "이미 다른 파일이 등록되었거나 프로젝트 상태가 변경됐습니다.")))
                .flatMap(slot -> {
                    var response = new ProjectFileResponse(
                            Long.toString(slot.id()), type, slot.originalName(), pdf.size(), "UPLOADED");
                    if (slot.uploaded()) {
                        return Mono.just(new UploadResult(response, false));
                    }

                    return put(path, key)
                            .then(repository.markUploaded(slot.id(), projectId, userId))
                            .switchIfEmpty(Mono.error(new ResponseStatusException(
                                    HttpStatus.CONFLICT, "파일을 등록할 수 없는 프로젝트입니다.")))
                            .map(created -> new UploadResult(response, created));
                });
    }

    private Mono<Void> put(Path path, String key) {
        var request = PutObjectRequest.builder()
                .bucket(bucket)
                .key(key)
                .contentType("application/pdf")
                .build();

        // SDK의 최초 자격 증명 조회가 블로킹할 수 있어 이벤트 루프 밖에서 호출한다.
        return Mono.defer(() -> Mono.fromFuture(s3.putObject(request, AsyncRequestBody.fromFile(path))))
                .subscribeOn(Schedulers.boundedElastic())
                .onErrorMap(error -> new ResponseStatusException(
                        HttpStatus.SERVICE_UNAVAILABLE,
                        "파일 저장에 실패했습니다. 같은 파일로 다시 시도해 주세요.",
                        error))
                .then();
    }

    private Mono<Void> deleteTemp(Path path) {
        return Mono.fromCallable(() -> Files.deleteIfExists(path))
                .subscribeOn(Schedulers.boundedElastic())
                .onErrorResume(error -> {
                    log.warn("업로드 임시 파일 정리에 실패했습니다.", error);
                    return Mono.empty();
                })
                .then();
    }
}
