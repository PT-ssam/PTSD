package com.ptssam.backendapi.domain.projects.service;

import com.ptssam.backendapi.domain.projects.dto.FileEmbeddingArtifact;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.node.JsonNodeFactory;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Objects;
import java.util.stream.Stream;

final class LegacyFileEmbeddingArtifact {
    private static final int CHUNK_CHARACTERS = 2000;

    private LegacyFileEmbeddingArtifact() {}

    // 구형 산출물은 검색 입력에 제목/그림 설명을 포함한다. 파싱 원본과 일치할 때만 실제 원문 구간을 복원한다.
    static List<FileEmbeddingArtifact.Chunk> restore(FileEmbeddingArtifact artifact, JsonNode parsed) {
        if (parsed == null || !"ptssam.parse/v1".equals(parsed.path("schema").asString(null))
                || !artifact.sourceSha256().equals(parsed.path("source").path("sha256").asString(null))
                || !parsed.path("elements").isArray()) {
            throw invalid();
        }
        var elements = new HashMap<String, JsonNode>();
        for (JsonNode element : parsed.path("elements")) {
            String id = element.path("id").asString(null);
            if (id == null || elements.putIfAbsent(id, element) != null) throw invalid();
        }

        var restored = new ArrayList<FileEmbeddingArtifact.Chunk>();
        for (var chunk : artifact.chunks()) {
            if (chunk == null || chunk.elementId() == null || chunk.chunkId() == null) throw invalid();
            JsonNode element = elements.get(chunk.elementId());
            if (element == null) throw invalid();
            var citation = restoreChunk(artifact.fileId(), chunk, element);
            if (citation != null) restored.add(citation);
        }
        return restored;
    }

    private static FileEmbeddingArtifact.Chunk restoreChunk(String fileId, FileEmbeddingArtifact.Chunk chunk,
                                                             JsonNode element) {
        String text = element.path("text").asString("");
        boolean figure = "figure".equals(element.path("type").asString(null));
        JsonNode asset = nullIfAbsent(element.path("figure").path("asset"));
        JsonNode loc = location(element.path("loc"));
        JsonNode sections = nullIfAbsent(element.path("section_path"));
        var storedSections = JsonNodeFactory.instance.arrayNode();
        if (chunk.sectionPath() == null || chunk.sectionPath().stream().anyMatch(Objects::isNull)) throw invalid();
        chunk.sectionPath().forEach(storedSections::add);
        // 같은 문구가 다른 페이지에 반복되어도 예전 청크의 인용 위치를 바꾸지 않는다.
        if (!loc.equals(chunk.loc())
                || !Objects.equals(asset, nullIfAbsent(chunk.asset()))
                || (sections == null ? !storedSections.isEmpty() : !sections.equals(storedSections))
                || (asset != null && !asset.isTextual())) {
            throw invalid();
        }
        JsonNode analysis = element.path("figure").path("analysis");
        String indexedText = figure ? String.join("\n", Stream.of(analysis.path("title").asString(""),
                analysis.path("description").asString(""), text).filter(s -> !s.isEmpty()).toList()) : text;

        int number = chunkNumber(fileId + ":" + chunk.elementId() + "#", chunk.chunkId());
        int length = indexedText.codePointCount(0, indexedText.length());
        if (number > (length - 1) / CHUNK_CHARACTERS || length == 0 || chunk.text() == null) throw invalid();

        int start = indexedText.offsetByCodePoints(0, number * CHUNK_CHARACTERS);
        int count = Math.min(CHUNK_CHARACTERS, length - number * CHUNK_CHARACTERS);
        int end = indexedText.offsetByCodePoints(start, count);
        String section = String.join(" > ", chunk.sectionPath());
        String excerpt = strip(indexedText.substring(start, end));
        String searchText = section.isEmpty() ? excerpt : section + "\n" + excerpt;
        if (excerpt.isEmpty() || !chunk.text().equals(searchText)) throw invalid();

        int originalStart = indexedText.length() - text.length();
        if (text.isEmpty() || end <= originalStart) return null;
        String quote = strip(indexedText.substring(Math.max(start, originalStart), end));
        if (quote.isEmpty()) return null;

        var ref = JsonNodeFactory.instance.objectNode().put("elementId", chunk.elementId());
        ref.set("loc", loc);
        ref.putObject("textRange").put("start", 0).put("end", quote.codePointCount(0, quote.length()));
        if (asset != null && !asset.asString().isEmpty()) ref.set("asset", asset);
        return new FileEmbeddingArtifact.Chunk(chunk.chunkId(), quote, chunk.sectionPath(), List.of(ref),
                chunk.vector(), null, null, null);
    }

    private static JsonNode location(JsonNode value) {
        JsonNode loc = nullIfAbsent(value);
        if (loc == null) return JsonNodeFactory.instance.objectNode();
        if (!loc.isObject()) throw invalid();
        return loc;
    }

    private static JsonNode nullIfAbsent(JsonNode node) {
        return node == null || node.isMissingNode() || node.isNull() ? null : node;
    }

    private static int chunkNumber(String prefix, String key) {
        if (!key.startsWith(prefix)) throw invalid();
        try {
            int number = Integer.parseInt(key.substring(prefix.length()));
            if (number < 0 || !key.equals(prefix + number)) throw invalid();
            return number;
        } catch (NumberFormatException error) {
            throw invalid();
        }
    }

    // Python에서 생성한 기존 청크와 같은 유니코드 공백 범위를 제거한다.
    private static String strip(String text) {
        return text.replaceAll("(?U)\\A[\\s\\x1c-\\x1f]+|[\\s\\x1c-\\x1f]+\\z", "");
    }

    private static IllegalArgumentException invalid() {
        return new IllegalArgumentException("구형 임베딩의 인용 원문을 확인할 수 없습니다.");
    }
}
