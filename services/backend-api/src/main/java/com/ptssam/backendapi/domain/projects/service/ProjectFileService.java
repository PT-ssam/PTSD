package com.ptssam.backendapi.domain.projects.service;


import com.ptssam.backendapi.domain.projects.dto.InspectedFile;
import com.ptssam.backendapi.domain.projects.dto.ProjectFileResponse;
import com.ptssam.backendapi.domain.projects.dto.UploadResult;
import com.ptssam.backendapi.domain.projects.entity.ProjectFileType;
import com.ptssam.backendapi.domain.projects.entity.ProjectStatus;
import com.ptssam.backendapi.domain.projects.repository.ProjectFileRepository;
import com.ptssam.backendapi.domain.projects.repository.ProjectRepository;
import com.ptssam.backendapi.global.config.S3ClientConfiguration;
import lombok.extern.slf4j.Slf4j;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.http.HttpStatus;
import org.springframework.http.codec.multipart.FilePart;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.util.StringUtils;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Mono;
import reactor.core.scheduler.Schedulers;
import software.amazon.awssdk.core.async.AsyncRequestBody;
import software.amazon.awssdk.services.s3.S3AsyncClient;
import software.amazon.awssdk.services.s3.model.PutObjectRequest;

import java.nio.file.Files;
import java.nio.file.Path;

@Slf4j
@Service
@ConditionalOnProperty(prefix = "aws.s3", name = "enabled", havingValue = "true")
public class ProjectFileService {
    private final ProjectFileRepository repository;
    private final ProjectRepository projects;
    private final S3AsyncClient s3;
    private final String bucket;
    private final DocumentFileInspector fileInspector;
    private final FileStorageRolloutGate rolloutGate;

    public ProjectFileService(
            ProjectFileRepository repository,
            ProjectRepository projects,
            S3AsyncClient s3,
            S3ClientConfiguration.S3Properties properties,
            DocumentFileInspector fileInspector, FileStorageRolloutGate rolloutGate) {
        this.repository = repository;
        this.projects = projects;
        this.s3 = s3;
        this.bucket = properties.bucket();
        this.fileInspector = fileInspector;
        this.rolloutGate = rolloutGate;
    }


    // 현재 등록 회차에서만 파일을 추가한다. 같은 내용·형식의 재전송은 기존 파일을 재사용한다.
    // TODO: 등록 완료 후 추가자료 추가·교체·삭제와 재분석 정책 확정
    public Mono<UploadResult> upload(long userId, long projectId, ProjectFileType type, FilePart file, Long retryFileId,
                                     long analysisAttempt) {
        String originalName = StringUtils.getFilename(file.filename().replace('\\', '/'));
        if (originalName == null || originalName.isBlank() || originalName.length() > 255) {
            return Mono.error(new ResponseStatusException(
                    HttpStatus.BAD_REQUEST, "파일 이름을 확인해 주세요."));
        }

        return repository.isOwnedUploadAllowed(projectId, userId, analysisAttempt)
                .switchIfEmpty(Mono.error(new ResponseStatusException(
                        HttpStatus.NOT_FOUND, "프로젝트를 찾을 수 없습니다.")))
                .filter(Boolean.TRUE::equals)
                .switchIfEmpty(Mono.error(new ResponseStatusException(
                        HttpStatus.CONFLICT, "파일을 등록할 수 있는 상태나 분석 회차가 아닙니다. 제안을 다시 열어 주세요.")))
                .then(Mono.defer(rolloutGate::verify))
                .then(Mono.usingWhen(
                        Mono.fromCallable(() -> Files.createTempFile("ptssam-upload-", ".upload"))
                                .subscribeOn(Schedulers.boundedElastic()),
                        path -> file.transferTo(path)
                                .then(fileInspector.inspect(path, originalName))
                                .flatMap(inspected -> store(path, userId, projectId, type, originalName, inspected, retryFileId,
                                        analysisAttempt)),
                        this::deleteTemp,
                        (path, error) -> deleteTemp(path),
                        this::deleteTemp));
    }

    // /complete와 같은 프로젝트 잠금으로 파일 취소와 파싱 작업 제거를 함께 반영한다.
    // 원본 키와 파일 행은 운영자가 일괄 정리할 때까지 보존한다.
    @Transactional
    public Mono<Void> delete(long userId, long projectId, long fileId) {
        return projects.lockOwnedStatus(projectId, userId)
                .switchIfEmpty(Mono.error(new ResponseStatusException(HttpStatus.NOT_FOUND, "프로젝트를 찾을 수 없습니다.")))
                .filter(ProjectStatus.UPLOADING::equals)
                .switchIfEmpty(Mono.error(new ResponseStatusException(HttpStatus.CONFLICT, "등록 중인 프로젝트만 파일을 취소할 수 있습니다.")))
                .flatMap(status -> repository.isLockedDuringRepair(projectId, fileId))
                .filter(locked -> !locked)
                .switchIfEmpty(Mono.error(new ResponseStatusException(
                        HttpStatus.CONFLICT, "이전 제출에서 유지한 파일은 취소할 수 없습니다.")))
                .flatMap(locked -> repository.cancelFile(projectId, fileId))
                .filter(count -> count == 1)
                .switchIfEmpty(Mono.error(new ResponseStatusException(HttpStatus.NOT_FOUND, "파일을 찾을 수 없습니다.")))
                .then(repository.deleteParsingJob(projectId, fileId));
    }

    // 같은 내용·형식이면 기존 ID와 키를 재사용한다. 예약이 끝난 뒤 S3에 전송한다.
    private Mono<UploadResult> store(
            Path path, long userId, long projectId, ProjectFileType type, String name, InspectedFile inspected, Long retryFileId,
            long analysisAttempt) {
        return repository.reserve(projectId, userId, type, name, inspected, retryFileId, analysisAttempt)
                .switchIfEmpty(Mono.error(new ResponseStatusException(
                        HttpStatus.CONFLICT, retryFileId == null ? "종류별 파일 한도에 도달했거나 프로젝트 상태가 변경됐습니다."
                                : "재시도할 파일이 현재 등록 정보와 일치하지 않습니다.")))
                .flatMap(reservedFile -> {
                    var response = new ProjectFileResponse(
                            Long.toString(reservedFile.fileId()), type, reservedFile.originalName(), inspected.size(), "UPLOADED");
                    if (reservedFile.uploaded()) {
                        return Mono.just(new UploadResult(response, false));
                    }

                    return put(path, reservedFile.storageKey(), inspected.format().getContentType())
                            .then(repository.markUploadedAndEnqueueParsing(
                                    reservedFile.fileId(), projectId, userId, reservedFile.storageKey(), analysisAttempt))
                            .switchIfEmpty(Mono.error(new ResponseStatusException(
                                    HttpStatus.CONFLICT, "파일을 등록할 수 없는 프로젝트입니다.")))
                            .map(created -> new UploadResult(response, created));
                });
    }

    // 백엔드의 임시 파일을 지정한 S3 키에 업로드한다.
    private Mono<Void> put(Path path, String key, String contentType) {
        var request = PutObjectRequest.builder()
                .bucket(bucket)
                .key(key)
                .contentType(contentType)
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
