package com.ptssam.backendapi.domain.projects.service;

import com.ptssam.backendapi.domain.projects.dto.FileEmbeddingArtifact;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.node.JsonNodeFactory;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.regex.Pattern;
import java.util.stream.Stream;

final class LegacyFileEmbeddingArtifact {
    private static final int CHUNK_CHARACTERS = 2000;
    private static final Pattern TABLE_RULE = Pattern.compile("(?U)^\\|(?:\\s*:?-{3,}:?\\s*\\|)+\\s*$");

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
        var tablePieces = new HashMap<String, List<String>>();
        for (var chunk : artifact.chunks()) {
            if (chunk == null || chunk.elementId() == null || chunk.chunkId() == null) throw invalid();
            JsonNode element = elements.get(chunk.elementId());
            if (element == null) throw invalid();
            var citation = restoreChunk(artifact.fileId(), chunk, element, tablePieces);
            if (citation != null) restored.add(citation);
        }
        return restored;
    }

    private static FileEmbeddingArtifact.Chunk restoreChunk(String fileId, FileEmbeddingArtifact.Chunk chunk,
                                                             JsonNode element, Map<String, List<String>> tablePieces) {
        String text = element.path("text").asString("");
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
        int number = chunkNumber(fileId + ":" + chunk.elementId() + "#", chunk.chunkId());
        String section = String.join(" > ", chunk.sectionPath());
        String prefix = section.isEmpty() ? "" : section + "\n";
        if (chunk.text() == null || !chunk.text().startsWith(prefix)) throw invalid();
        String excerpt = chunk.text().substring(prefix.length());
        String quote = switch (element.path("type").asString("")) {
            case "figure" -> figureQuote(text, element.path("figure").path("analysis"), number, excerpt);
            case "table" -> tableQuote(text, number, excerpt, chunk.elementId(), tablePieces);
            default -> sliceQuote(text, 0, text.length(), number, excerpt);
        };
        if (quote == null) throw invalid();
        if (quote.isEmpty()) return null;

        var ref = JsonNodeFactory.instance.objectNode().put("elementId", chunk.elementId());
        ref.set("loc", loc);
        ref.putObject("textRange").put("start", 0).put("end", quote.codePointCount(0, quote.length()));
        if (asset != null && !asset.asString().isEmpty()) ref.set("asset", asset);
        return new FileEmbeddingArtifact.Chunk(chunk.chunkId(), quote, chunk.sectionPath(), List.of(ref),
                chunk.vector(), null, null, null);
    }

    private static String figureQuote(String text, JsonNode analysis, int number, String excerpt) {
        String context = String.join("\n", Stream.of(analysis.path("title").asString(""),
                analysis.path("description").asString("")).filter(s -> !s.isEmpty()).toList());
        String prefix = context.isEmpty() || text.isEmpty() ? context : context + "\n";
        String legacyText = prefix + text;
        String quote = sliceQuote(legacyText, prefix.length(), legacyText.length(), number, excerpt);
        if (quote != null) return quote;

        // 표·그림 개선 버전은 본문 뒤에 이미지에서 추출한 값을 붙였다.
        String values = figureValues(analysis.path("data"));
        if (values.isEmpty()) return null;
        String enhancedText = legacyText.isEmpty() ? values : legacyText + "\n" + values;
        return sliceQuote(enhancedText, prefix.length(), legacyText.length(), number, excerpt);
    }

    private static String figureValues(JsonNode data) {
        var lines = new ArrayList<String>();
        for (JsonNode pair : data.path("key_values")) {
            String key = pair.path("key").asString(null);
            String value = pair.path("value").asString(null);
            if (notEmpty(key) || notEmpty(value)) {
                lines.add((key == null ? "None" : key) + ": " + (value == null ? "None" : value));
            }
        }
        JsonNode table = data.path("table");
        appendRow(lines, table.path("header"));
        for (JsonNode row : table.path("rows")) appendRow(lines, row);
        return lines.isEmpty() ? "" : "[그림에서 읽은 값]\n" + String.join("\n", lines);
    }

    private static void appendRow(List<String> lines, JsonNode row) {
        var cells = new ArrayList<String>();
        for (JsonNode cell : row) cells.add(cell.asString(""));
        if (cells.stream().anyMatch(LegacyFileEmbeddingArtifact::notEmpty)) {
            lines.add(String.join(" | ", cells));
        }
    }

    private static boolean notEmpty(String value) {
        return value != null && !value.isEmpty();
    }

    // null은 저장된 검색 문구와 불일치, 빈 문자열은 일치했지만 원문 인용 구간이 없다는 뜻이다.
    private static String sliceQuote(String indexed, int originalStart, int originalEnd, int number, String expected) {
        int length = characters(indexed);
        if (length == 0 || number > (length - 1) / CHUNK_CHARACTERS) return null;
        int start = indexed.offsetByCodePoints(0, number * CHUNK_CHARACTERS);
        int end = indexed.offsetByCodePoints(start, Math.min(CHUNK_CHARACTERS, length - number * CHUNK_CHARACTERS));
        String excerpt = strip(indexed.substring(start, end));
        if (excerpt.isEmpty() || !excerpt.equals(expected)) return null;
        int quoteStart = Math.max(start, originalStart);
        int quoteEnd = Math.min(end, originalEnd);
        return quoteStart < quoteEnd ? strip(indexed.substring(quoteStart, quoteEnd)) : "";
    }

    private static String tableQuote(String text, int number, String excerpt, String elementId,
                                     Map<String, List<String>> cache) {
        String quote = sliceQuote(text, 0, text.length(), number, excerpt);
        if (quote != null) return quote;
        List<String> pieces = cache.computeIfAbsent(elementId, id -> splitLegacyTable(text));
        if (number >= pieces.size() || excerpt.isEmpty() || !excerpt.equals(strip(pieces.get(number)))) return null;
        if (number == 0) return excerpt;
        List<String> lines = List.of(text.split("\\n", -1));
        int rule = tableRule(lines);
        return strip(pieces.get(number).substring(repeatHeader(lines, rule).length()));
    }

    private static List<String> splitLegacyTable(String text) {
        if (characters(text) <= CHUNK_CHARACTERS) return List.of();
        List<String> lines = List.of(text.split("\\n", -1));
        int rule = tableRule(lines);
        if (rule < 1) return List.of();
        String repeat = repeatHeader(lines, rule);
        if (characters(repeat) > CHUNK_CHARACTERS / 2) return List.of();

        var pieces = new ArrayList<String>();
        String head = String.join("\n", lines.subList(0, rule + 1));
        var rows = new ArrayList<String>();
        for (String row : lines.subList(rule + 1, lines.size())) {
            int room = CHUNK_CHARACTERS - characters(head) - 1;
            if (!rows.isEmpty() && characters(String.join("\n", rows)) + 1 + characters(row) > room) {
                pieces.add(head + "\n" + String.join("\n", rows));
                head = repeat;
                rows.clear();
                room = CHUNK_CHARACTERS - characters(head) - 1;
            }
            // 원래 파이썬 작성기와 같은 코드 포인트 위치를 사용한다.
            while (characters(row) > room) {
                int cut = row.offsetByCodePoints(0, Math.min(characters(row), Math.max(room, 1)));
                rows.add(row.substring(0, cut));
                pieces.add(head + "\n" + String.join("\n", rows));
                row = row.substring(cut);
                head = repeat;
                rows.clear();
                room = CHUNK_CHARACTERS - characters(head) - 1;
            }
            rows.add(row);
        }
        if (!rows.isEmpty()) pieces.add(head + "\n" + String.join("\n", rows));
        else if (pieces.isEmpty()) pieces.add(head);
        return pieces;
    }

    private static int tableRule(List<String> lines) {
        for (int index = 0; index < lines.size(); index++) {
            if (TABLE_RULE.matcher(strip(lines.get(index))).matches()) return index;
        }
        return -1;
    }

    private static String repeatHeader(List<String> lines, int rule) {
        String head = String.join("\n", lines.subList(0, rule + 1));
        return characters(head) <= CHUNK_CHARACTERS / 2 ? head : String.join("\n", lines.subList(rule - 1, rule + 1));
    }

    private static int characters(String text) {
        return text.codePointCount(0, text.length());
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
