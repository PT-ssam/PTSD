package com.ptssam.backendapi.domain.projects.service;


import com.ptssam.backendapi.domain.projects.dto.Pdf;
import com.ptssam.backendapi.domain.projects.dto.ProjectFileResponse;
import com.ptssam.backendapi.domain.projects.dto.ProjectFileSlot;
import com.ptssam.backendapi.domain.projects.dto.UploadResult;
import com.ptssam.backendapi.domain.projects.entity.ProjectFileType;
import com.ptssam.backendapi.domain.projects.entity.ProjectStatus;
import com.ptssam.backendapi.domain.projects.repository.ProjectFileRepository;
import com.ptssam.backendapi.domain.projects.repository.ProjectRepository;
import com.ptssam.backendapi.global.config.S3ClientConfiguration;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.http.HttpStatus;
import org.springframework.http.codec.multipart.FilePart;
import org.springframework.stereotype.Service;
import org.springframework.transaction.ReactiveTransactionManager;
import org.springframework.transaction.TransactionDefinition;
import org.springframework.transaction.reactive.TransactionalOperator;
import org.springframework.transaction.support.DefaultTransactionDefinition;
import org.springframework.util.StringUtils;
import org.springframework.util.unit.DataSize;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Mono;
import reactor.core.scheduler.Schedulers;
import software.amazon.awssdk.core.async.AsyncRequestBody;
import software.amazon.awssdk.services.s3.S3AsyncClient;
import software.amazon.awssdk.services.s3.model.DeleteObjectRequest;
import software.amazon.awssdk.services.s3.model.PutObjectRequest;

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.DigestInputStream;
import java.security.MessageDigest;
import java.util.Arrays;
import java.util.HexFormat;
import java.util.UUID;

@Slf4j
@Service
@ConditionalOnProperty(prefix = "aws.s3", name = "enabled", havingValue = "true")
public class ProjectFileService {
    private final ProjectFileRepository repository;
    private final ProjectRepository projectRepository;
    private final TransactionalOperator transactions;
    private final S3AsyncClient s3;
    private final String bucket;
    private final long maxBytes;

    public ProjectFileService(
            ProjectFileRepository repository,
            ProjectRepository projectRepository,
            ReactiveTransactionManager transactionManager,
            S3AsyncClient s3,
            S3ClientConfiguration.S3Properties properties,
            @Value("${spring.webflux.multipart.max-disk-usage-per-part}") DataSize maxSize) {
        this.repository = repository;
        this.projectRepository = projectRepository;
        var definition = new DefaultTransactionDefinition();
        definition.setIsolationLevel(TransactionDefinition.ISOLATION_READ_COMMITTED);
        this.transactions = TransactionalOperator.create(transactionManager, definition);
        this.s3 = s3;
        this.bucket = properties.bucket();
        this.maxBytes = maxSize.toBytes();
    }


    // 최초 업로드는 UPLOADING에서, 발표자료 교체는 세션 기록이 없을 때 허용한다.
    public Mono<UploadResult> upload(long userId, long projectId, ProjectFileType type, FilePart file) {
        String originalName = StringUtils.getFilename(file.filename().replace('\\', '/'));
        if (originalName == null || originalName.isBlank() || originalName.length() > 255) {
            return Mono.error(new ResponseStatusException(
                    HttpStatus.BAD_REQUEST, "파일 이름을 확인해 주세요."));
        }

        return repository.findOwnedStatus(projectId, userId)
                .switchIfEmpty(Mono.error(new ResponseStatusException(
                        HttpStatus.NOT_FOUND, "프로젝트를 찾을 수 없습니다.")))
                .filter(status -> type == ProjectFileType.PRESENTATION || ProjectStatus.UPLOADING.name().equals(status))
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

    // 기존 발표자료가 있으면 교체하고, 그 외에는 일반 업로드로 처리한다.
    private Mono<UploadResult> store(
            Path path, long userId, long projectId, ProjectFileType type, String name, Pdf pdf) {
        // 같은 파일을 재전송하면 동일한 S3 키와 DB 행을 사용한다.
        String key = "projects/" + projectId + "/" + type.name() + "/" + pdf.sha256() + ".pdf";

        Mono<UploadResult> upload = Mono.defer(() -> storeUpload(path, userId, projectId, type, name, key, pdf.size()));
        if (type == ProjectFileType.PRESENTATION) {
            return repository.findPresentation(projectId)
                    .flatMap(current -> replacePresentation(path, userId, projectId, current, name, pdf))
                    .switchIfEmpty(upload);
        }
        return upload;
    }

    // 파일별 DB 행을 예약하고, S3 저장이 끝나면 UPLOADED로 바꾼다.
    // RFP는 내용이 다른 파일마다 새 행을 만든다. 같은 내용 재시도는 예약된 행과 S3 키를 재사용한다.
    private Mono<UploadResult> storeUpload(
            Path path, long userId, long projectId, ProjectFileType type, String name, String key, long size) {
        return repository.reserve(projectId, userId, type, name, key, size)
                .switchIfEmpty(Mono.error(new ResponseStatusException(
                        HttpStatus.CONFLICT, "이미 다른 파일이 등록되었거나 프로젝트 상태가 변경됐습니다.")))
                .flatMap(slot -> {
                    var response = new ProjectFileResponse(
                            Long.toString(slot.id()), type, slot.originalName(), size, "UPLOADED");
                    if (slot.uploaded()) {
                        return Mono.just(new UploadResult(response, false));
                    }

                    return put(path, key)
                            .then(repository.markUploaded(slot.id(), projectId, userId, key))
                            .switchIfEmpty(Mono.error(new ResponseStatusException(
                                    HttpStatus.CONFLICT, "파일을 등록할 수 없는 프로젝트입니다.")))
                            .map(created -> new UploadResult(response, created));
                });
    }

    // 새 발표자료가 S3에 저장되면 DB를 갱신하고 기존 S3 파일을 정리한다.
    private Mono<UploadResult> replacePresentation(
            Path path, long userId, long projectId, ProjectFileSlot current, String name, Pdf pdf) {
        String suffix = "/" + pdf.sha256() + ".pdf";
        return requireNoSessions(projectId).then(Mono.defer(() -> {
            if (current.uploaded() && current.storageKey().endsWith(suffix)) {
                return Mono.just(new UploadResult(new ProjectFileResponse(Long.toString(current.id()),
                        ProjectFileType.PRESENTATION, current.originalName(), pdf.size(), "UPLOADED"), false));
            }
            // 각 요청이 다른 키를 쓰므로 경합에서 진 요청도 자기 객체만 정리할 수 있다.
            return Mono.fromSupplier(() -> "projects/" + projectId + "/PRESENTATION/" + UUID.randomUUID() + suffix)
                    .subscribeOn(Schedulers.boundedElastic())
                    .flatMap(key -> put(path, key)
                            .onErrorResume(ResponseStatusException.class, error -> discardObject(key).then(Mono.error(error)))
                            .then(commitPresentation(userId, projectId, current, name, key, pdf.size()))
                            .then(discardObject(current.storageKey()))
                            .thenReturn(new UploadResult(new ProjectFileResponse(Long.toString(current.id()),
                                    ProjectFileType.PRESENTATION, name, pdf.size(), "UPLOADED"), !current.uploaded())));
        }));
    }

    // 첫 세션이 생성되거나 다른 교체가 먼저 끝났으면 DB 갱신을 거절한다.
    private Mono<Boolean> commitPresentation(
            long userId, long projectId, ProjectFileSlot current, String name, String key, long size) {
        // 프로젝트를 잠근 뒤 별도 쿼리로 확인해야 대기 중 커밋된 첫 세션까지 볼 수 있다.
        return transactions.transactional(projectRepository.lockOwnedStatus(projectId, userId)
                        .switchIfEmpty(Mono.error(new ResponseStatusException(
                                HttpStatus.NOT_FOUND, "프로젝트를 찾을 수 없습니다.")))
                        .then(requireNoSessions(projectId))
                        .then(repository.replacePresentation(projectId, current, name, key, size))
                        .filter(Boolean.TRUE::equals)
                        .switchIfEmpty(Mono.error(new ResponseStatusException(
                                HttpStatus.CONFLICT, "발표자료가 변경됐습니다. 파일 목록을 다시 확인해 주세요."))))
                // 커밋 결과를 모르는 DB 오류에서는 새 키를 삭제하지 않는다.
                .onErrorResume(ResponseStatusException.class, error -> discardObject(key).then(Mono.error(error)));
    }

    // 종료된 세션을 포함해 세션 기록이 하나라도 있으면 교체를 막는다.
    private Mono<Void> requireNoSessions(long projectId) {
        return repository.hasSessions(projectId).flatMap(exists -> {
            if (exists) {
                return Mono.error(new ResponseStatusException(
                        HttpStatus.CONFLICT, "세션 기록이 있는 프로젝트는 발표자료를 교체할 수 없습니다."));
            }
            return Mono.empty();
        });
    }

    // 백엔드의 임시 PDF를 지정한 S3 키에 업로드한다.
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

    // 교체가 끝난 기존 발표자료 또는 교체 실패로 사용하지 않는 새 발표자료를 S3에서 삭제한다.
    private Mono<Void> discardObject(String key) {
        var request = DeleteObjectRequest.builder().bucket(bucket).key(key).build();
        return Mono.defer(() -> Mono.fromFuture(s3.deleteObject(request)))
                .subscribeOn(Schedulers.boundedElastic())
                .doOnError(error -> log.warn("사용하지 않는 발표자료 정리에 실패했습니다. key={}", key, error))
                .onErrorComplete()
                .then();
    }

    // backend에 저장한 임시 파일(rfp, 제안서 등) 삭제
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
