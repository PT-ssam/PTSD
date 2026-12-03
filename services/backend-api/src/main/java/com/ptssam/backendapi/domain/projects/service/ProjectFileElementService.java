package com.ptssam.backendapi.domain.projects.service;

import com.ptssam.backendapi.domain.projects.dto.ProjectFileElementContextResponse;
import com.ptssam.backendapi.domain.projects.dto.ProjectFileElementContextResponse.Cell;
import com.ptssam.backendapi.domain.projects.dto.ProjectFileElementContextResponse.Element;
import com.ptssam.backendapi.domain.projects.dto.ProjectFileElementContextResponse.Table;
import com.ptssam.backendapi.domain.projects.repository.ProjectFileRepository;
import com.ptssam.backendapi.global.config.S3ClientConfiguration.S3Properties;
import lombok.RequiredArgsConstructor;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.core.io.buffer.DataBufferUtils;
import org.springframework.core.io.buffer.DefaultDataBufferFactory;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;
import reactor.core.scheduler.Schedulers;
import software.amazon.awssdk.core.async.AsyncResponseTransformer;
import software.amazon.awssdk.core.async.ResponsePublisher;
import software.amazon.awssdk.services.s3.S3AsyncClient;
import software.amazon.awssdk.services.s3.model.GetObjectRequest;
import software.amazon.awssdk.services.s3.model.GetObjectResponse;
import software.amazon.awssdk.services.s3.model.S3Exception;
import tools.jackson.core.JsonParser;
import tools.jackson.core.JsonToken;
import tools.jackson.databind.DeserializationFeature;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.ObjectMapper;

import java.io.InputStream;
import java.time.Duration;
import java.util.ArrayList;
import java.util.List;
import java.util.Set;

@Service
@RequiredArgsConstructor
@ConditionalOnProperty(prefix = "aws.s3", name = "enabled", havingValue = "true")
public class ProjectFileElementService {
    private static final int MAX_ARTIFACT_BYTES = 64 * 1024 * 1024;
    private static final int STREAM_BUFFER_COUNT = 4;
    private static final Duration READ_TIMEOUT = Duration.ofSeconds(30);
    private static final Set<String> LOCATION_FIELDS = Set.of(
            "page", "logical_page", "bbox", "slide", "sheet", "cell", "cellRange", "section", "paragraph", "row", "half",
            "locator", "page_estimated");

    private final ProjectFileRepository files;
    private final S3AsyncClient s3;
    private final S3Properties properties;
    private final ObjectMapper mapper;

    // 소유권과 파일 상태를 확인한 뒤에만 해당 파일의 파싱본을 읽는다.
    public Mono<ProjectFileElementContextResponse> get(
            long userId, long projectId, long fileId, String elementId, int context) {
        if (context < 0 || context > 1) {
            return Mono.error(new ResponseStatusException(HttpStatus.BAD_REQUEST, "context는 0 또는 1이어야 합니다."));
        }

        return files.findOwnedParsedDocumentKey(userId, projectId, fileId)
                .switchIfEmpty(Mono.error(notFound()))
                .flatMap(key -> {
                    Mono<String> quote = elementId.matches("paragraph:[0-9]+")
                            ? files.findLegacyReportQuote(projectId, fileId, elementId) : Mono.empty();
                    return quote.defaultIfEmpty("").flatMap(text ->
                            readObject(key, Long.toString(fileId), elementId, context == 1, text));
                });
    }

    // S3 연결과 JSON 파싱은 이벤트 루프 밖에서 수행한다. 필요한 요소까지 읽으면 스트림을 닫는다.
    private Mono<ProjectFileElementContextResponse> readObject(
            String key, String fileId, String elementId, boolean includeNeighbors, String quote) {
        var request = GetObjectRequest.builder().bucket(properties.bucket()).key(key).build();
        return Mono.fromFuture(() -> s3.getObject(request, AsyncResponseTransformer.toPublisher()))
                .subscribeOn(Schedulers.boundedElastic())
                .flatMap(response -> Mono.using(
                        () -> openBody(response),
                        input -> Mono.fromCallable(() -> {
                            Long contentLength = response.response().contentLength();
                            if (contentLength != null && contentLength > MAX_ARTIFACT_BYTES) {
                                throw unavailable();
                            }
                            return decode(input, fileId, elementId, includeNeighbors, quote);
                        }))
                        .subscribeOn(Schedulers.boundedElastic()))
                .timeout(READ_TIMEOUT)
                .onErrorMap(error -> !(error instanceof ResponseStatusException),
                        error -> error instanceof S3Exception s3Error && s3Error.statusCode() == 404
                                ? notFound() : unavailable());
    }

    private InputStream openBody(ResponsePublisher<GetObjectResponse> response) {
        // Content-Length가 없거나 실제 수신량과 다른 경우에도 바이트 상한을 적용한다.
        var buffers = Flux.defer(() -> {
            var remaining = new long[]{MAX_ARTIFACT_BYTES};
            return Flux.from(response).map(bytes -> {
                remaining[0] -= bytes.remaining();
                if (remaining[0] < 0) {
                    throw unavailable();
                }
                return DefaultDataBufferFactory.sharedInstance.wrap(bytes);
            });
        });
        return DataBufferUtils.subscriberInputStream(buffers, STREAM_BUFFER_COUNT);
    }

    private ProjectFileElementContextResponse decode(
            InputStream input, String fileId, String elementId, boolean includeNeighbors, String quote) {
        try (var parser = mapper.createParser(input)) {
            if (parser.nextToken() != JsonToken.START_OBJECT) {
                throw unavailable();
            }
            while (parser.nextToken() == JsonToken.PROPERTY_NAME) {
                String name = parser.currentName();
                parser.nextToken();
                if ("elements".equals(name) && parser.hasToken(JsonToken.START_ARRAY)) {
                    return readElements(parser, fileId, elementId, includeNeighbors, quote);
                }
                parser.skipChildren();
            }
            throw unavailable();
        }
    }

    // 요소 ID의 숫자에 의존하지 않고 파싱본에 기록된 순서로 앞뒤 요소를 찾는다.
    private ProjectFileElementContextResponse readElements(
            JsonParser parser, String fileId, String elementId, boolean includeNeighbors, String quote) {
        // 배열 안의 한 요소만 읽으므로 다음 배열 토큰은 이 리더에서 검사하지 않는다.
        var elementReader = mapper.reader().without(DeserializationFeature.FAIL_ON_TRAILING_TOKENS);
        JsonNode previous = null;
        JsonNode exact = null;
        JsonNode candidate = null;
        JsonNode beforeCandidate = null;
        JsonNode afterCandidate = null;
        boolean ambiguous = false;
        while (parser.nextToken() == JsonToken.START_OBJECT) {
            JsonNode element = elementReader.readTree(parser);
            if (exact != null) {
                return new ProjectFileElementContextResponse(fileId, neighbor(previous), toElement(exact), neighbor(element));
            }
            if (elementId.equals(element.path("id").asString())) {
                if (!includeNeighbors) {
                    return new ProjectFileElementContextResponse(fileId, List.of(), toElement(element), List.of());
                }
                exact = element;
                continue;
            }
            // 파일 끝까지 확인해 같은 문구가 다른 요소에도 있으면 기존 404 처리를 유지한다.
            if (candidate != null && previous == candidate) {
                afterCandidate = element;
            }
            if (!quote.isEmpty() && element.path("text").asString("").contains(quote)) {
                ambiguous = candidate != null;
                candidate = element;
                beforeCandidate = previous;
            }
            previous = element;
        }
        if (!parser.hasToken(JsonToken.END_ARRAY)) {
            throw unavailable();
        }
        if (exact != null) {
            return new ProjectFileElementContextResponse(fileId, neighbor(previous), toElement(exact), List.of());
        }
        if (candidate == null || ambiguous) {
            throw notFound();
        }
        return new ProjectFileElementContextResponse(fileId, includeNeighbors ? neighbor(beforeCandidate) : List.of(),
                toElement(candidate), includeNeighbors ? neighbor(afterCandidate) : List.of());
    }

    private List<Element> neighbor(JsonNode node) {
        return node == null ? List.of() : List.of(toElement(node));
    }

    private Element toElement(JsonNode node) {
        var loc = mapper.createObjectNode();
        for (String name : LOCATION_FIELDS) {
            if (node.path("loc").has(name)) {
                loc.set(name, node.path("loc").get(name));
            }
        }
        return new Element(node.path("id").asString(), node.path("type").asString(),
                node.path("text").asString(""), loc, toTable(node.path("table")));
    }

    private static Table toTable(JsonNode table) {
        if (!table.isObject()) {
            return null;
        }
        int rows = readTableInt(table.path("rows"));
        int cols = readTableInt(table.path("cols"));
        JsonNode entries = table.path("cells");
        if (rows < 0 || cols < 0 || !entries.isArray()) {
            throw unavailable();
        }

        var cells = new ArrayList<Cell>();
        for (JsonNode cell : entries) {
            int row = readTableInt(cell.path("r"));
            int col = readTableInt(cell.path("c"));
            int rowSpan = cell.has("rs") ? readTableInt(cell.path("rs")) : 1;
            int colSpan = cell.has("cs") ? readTableInt(cell.path("cs")) : 1;
            if (row < 0 || col < 0 || row >= rows || col >= cols
                    || rowSpan < 1 || colSpan < 1 || rowSpan > rows - row || colSpan > cols - col) {
                throw unavailable();
            }
            cells.add(new Cell(row, col, rowSpan, colSpan, cell.path("text").asString("")));
        }
        return new Table(rows, cols, cells);
    }

    private static int readTableInt(JsonNode node) {
        if (!node.isIntegralNumber() || !node.canConvertToInt()) {
            throw unavailable();
        }
        return node.asInt();
    }

    private static ResponseStatusException notFound() {
        return new ResponseStatusException(HttpStatus.NOT_FOUND, "문서 원문 요소를 찾을 수 없습니다.");
    }

    private static ResponseStatusException unavailable() {
        return new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE, "문서 원문을 읽을 수 없습니다.");
    }
}
