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
import tools.jackson.databind.ObjectMapper;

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

    // AI가 만든 검색 벡터로 프로젝트 내 청크를 조회한다. 검색할 파일이 준비되기 전에는 빈 목록을 반환한다.
    public Mono<FileChunkSearchResponse> search(long projectId, FileChunkSearchRequest request) {
        int topK = request.topK() == null ? DEFAULT_TOP_K : request.topK();
        if (projectId <= 0 || !validScope(request) || request.model() == null || request.model().isBlank() || request.model().length() > 128
                || topK < 1 || topK > MAX_TOP_K || !validVector(request.queryEmbedding())
                || !validFileIds(request.fileIds())) {
            return Mono.error(new ResponseStatusException(HttpStatus.BAD_REQUEST, "청크 검색 요청을 확인해 주세요."));
        }

        Long[] fileIds = request.fileIds() == null ? new Long[0]
                : request.fileIds().stream().distinct().toArray(Long[]::new);
        return repository.search(projectId, request.jobId(), request.sessionId(), fileIds, request.model(),
                        unitVector(request.queryEmbedding()), topK)
                .map(result -> response(result, fileIds.length));
    }

    private static boolean validScope(FileChunkSearchRequest request) {
        return request.sessionId() == null ? request.jobId() != null
                : request.jobId() == null && request.sessionId() > 0;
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
        return new FileChunkSearchResponse(state(result), mapper.readTree(result.chunks()));
    }

    private static IndexStatus state(FileChunkSearchResult result) {
        if (result.failedCount() > 0) return IndexStatus.FAILED;
        if (result.mismatchedCount() > 0) return IndexStatus.MODEL_MISMATCH;
        if (result.fileCount() > 0 && result.fileCount() == result.readyCount()) return IndexStatus.READY;
        return IndexStatus.PENDING;
    }
}
