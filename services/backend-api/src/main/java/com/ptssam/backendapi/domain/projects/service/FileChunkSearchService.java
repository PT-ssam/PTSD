package com.ptssam.backendapi.domain.projects.service;

import com.ptssam.backendapi.domain.projects.dto.FileChunkSearchRequest;
import com.ptssam.backendapi.domain.projects.dto.FileChunkSearchResponse;
import com.ptssam.backendapi.domain.projects.dto.FileChunkSearchResponse.IndexStatus;
import com.ptssam.backendapi.domain.projects.dto.FileChunkSearchResult;
import com.ptssam.backendapi.domain.projects.repository.FileChunkSearchRepository;
import lombok.RequiredArgsConstructor;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Mono;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.ObjectMapper;

import java.util.ArrayList;
import java.util.List;

@Service
@RequiredArgsConstructor
public class FileChunkSearchService {
    private static final int DEFAULT_TOP_K = 8;
    private static final int MAX_TOP_K = 30;
    private static final int MAX_FILE_IDS = 100;
    private static final int DIMENSIONS = 1024;

    private final FileChunkSearchRepository repository;
    private final ObjectMapper mapper;

    // 제출 파일 일부가 실패해도 적재된 청크와 파일별 오류를 같은 응답으로 반환한다.
    public Mono<FileChunkSearchResponse> search(long projectId, FileChunkSearchRequest request) {
        boolean citationScan = request.afterChunkId() != null;
        int topK = request.topK() == null ? DEFAULT_TOP_K : request.topK();
        if (projectId <= 0 || !validScope(request) || !validFileIds(request.fileIds())
                || !(citationScan ? validCitationScan(request) : validSimilaritySearch(request, topK))) {
            return Mono.error(new ResponseStatusException(HttpStatus.BAD_REQUEST, "청크 검색 요청을 확인해 주세요."));
        }

        Long[] fileIds = request.fileIds() == null ? new Long[0]
                : request.fileIds().stream().distinct().toArray(Long[]::new);
        return repository.search(projectId, request.jobId(), request.attemptNo(), request.sessionId(), fileIds, request.model(),
                        citationScan ? null : unitVector(request.queryEmbedding()),
                        citationScan ? MAX_TOP_K : topK, request.afterChunkId())
                .map(result -> response(result, fileIds.length));
    }

    private static boolean validScope(FileChunkSearchRequest request) {
        Long attempt = request.attemptNo();
        if (attempt != null && (request.sessionId() != null || attempt < 1 || attempt > Integer.MAX_VALUE)) {
            return false;
        }
        return request.sessionId() == null ? request.jobId() != null
                : request.jobId() == null && request.sessionId() > 0;
    }

    // 원문 전체 확인은 현재 질문 생성 시도에만 허용한다. 0은 첫 페이지다.
    private static boolean validCitationScan(FileChunkSearchRequest request) {
        return request.attemptNo() != null && request.afterChunkId() >= 0
                && request.fileIds() != null && !request.fileIds().isEmpty()
                && request.model() == null && request.queryEmbedding() == null && request.topK() == null;
    }

    private static boolean validSimilaritySearch(FileChunkSearchRequest request, int topK) {
        return request.model() != null && !request.model().isBlank() && request.model().length() <= 128
                && topK >= 1 && topK <= MAX_TOP_K && validVector(request.queryEmbedding());
    }

    // float 크기가 극단적이어도 코사인 계산이 overflow/underflow하지 않도록 단위 벡터로 바꾼다.
    private static String unitVector(List<Float> vector) {
        double norm = Math.sqrt(vector.stream().mapToDouble(value -> (double) value * value).sum());
        return vector.stream().map(value -> (float) (value / norm)).toList().toString();
    }

    private static boolean validVector(List<Float> vector) {
        return vector != null && vector.size() == DIMENSIONS
                && vector.stream().allMatch(value -> value != null && Float.isFinite(value))
                && vector.stream().anyMatch(value -> value != 0f);
    }

    private static boolean validFileIds(List<Long> fileIds) {
        return fileIds == null || fileIds.size() <= MAX_FILE_IDS
                && fileIds.stream().allMatch(id -> id != null && id > 0);
    }

    private FileChunkSearchResponse response(FileChunkSearchResult result, int requestedCount) {
        if (!result.scopeFound() || requestedCount > 0 && result.fileCount() != requestedCount) {
            throw new ResponseStatusException(HttpStatus.NOT_FOUND, "해당 작업 또는 세션의 검색 범위를 찾을 수 없습니다.");
        }
        JsonNode fileErrors = mapper.readTree(result.fileErrors());
        var failedFileIds = new ArrayList<String>(fileErrors.size());
        fileErrors.forEach(error -> failedFileIds.add(error.path("fileId").asString()));
        Long nextChunkId = result.nextChunkId();
        return new FileChunkSearchResponse(state(result), mapper.readTree(result.chunks()), failedFileIds, fileErrors,
                nextChunkId == null ? null : nextChunkId.toString());
    }

    private static IndexStatus state(FileChunkSearchResult result) {
        if (result.failedCount() > 0) return result.readyCount() > 0 ? IndexStatus.PARTIAL : IndexStatus.FAILED;
        if (result.mismatchedCount() > 0) return IndexStatus.MODEL_MISMATCH;
        if (result.fileCount() > 0 && result.fileCount() == result.readyCount()) return IndexStatus.READY;
        return IndexStatus.PENDING;
    }
}
