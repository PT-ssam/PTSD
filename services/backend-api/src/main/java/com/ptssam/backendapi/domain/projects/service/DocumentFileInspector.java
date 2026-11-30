package com.ptssam.backendapi.domain.projects.service;

import com.ptssam.backendapi.domain.projects.dto.InspectedFile;
import com.ptssam.backendapi.domain.projects.entity.DocumentFormat;
import org.apache.commons.io.input.BoundedInputStream;
import org.apache.poi.poifs.filesystem.POIFSFileSystem;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.util.unit.DataSize;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Mono;
import reactor.core.scheduler.Schedulers;

import javax.xml.XMLConstants;
import javax.xml.stream.XMLInputFactory;
import javax.xml.stream.XMLStreamConstants;
import javax.xml.stream.XMLStreamException;
import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.io.InputStreamReader;
import java.net.URI;
import javax.xml.stream.XMLStreamReader;
import java.util.function.Function;
import java.nio.charset.CodingErrorAction;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.util.Arrays;
import java.util.HexFormat;
import java.util.HashMap;
import java.util.Map;
import java.util.zip.ZipFile;

@Component
public class DocumentFileInspector {
    private static final int XML_PREFIX_LIMIT = 64 * 1024;
    private final long maxBytes;

    public DocumentFileInspector(
            @Value("${spring.webflux.multipart.max-disk-usage-per-part}") DataSize maxSize) {
        this.maxBytes = maxSize.toBytes();
    }

    // 크기·확장자·문서 구조를 확인하고 전체 내용의 SHA-256을 계산한다.
    // 파일 읽기와 형식 검사는 이벤트 루프 밖에서 실행한다.
    // TODO: AI 파서와 암호화 문서·텍스트 인코딩의 상세 허용 범위 확정
    public Mono<InspectedFile> inspect(Path path, String filename) {
        return Mono.fromCallable(() -> {
            long size = Files.size(path);
            if (size > maxBytes) {
                throw new ResponseStatusException(
                        HttpStatus.CONTENT_TOO_LARGE, "파일 크기 제한을 초과했습니다.");
            }
            if (size == 0) throw invalidFormat();
            DocumentFormat format = DocumentFormat.fromFilename(filename);
            validate(path, format);

            MessageDigest digest = MessageDigest.getInstance("SHA-256");
            try (var input = Files.newInputStream(path)) {
                byte[] buffer = new byte[8192];
                int count;
                while ((count = input.read(buffer)) != -1) {
                    digest.update(buffer, 0, count);
                }
            }
            return new InspectedFile(size, HexFormat.of().formatHex(digest.digest()), format);
        }).subscribeOn(Schedulers.boundedElastic());
    }

    // 업로드 형식을 식별한다. 본문 전체의 정상 파싱 여부는 AI 분석 단계에서 확인한다.
    private void validate(Path path, DocumentFormat format) throws IOException {
        switch (format) {
            case PDF -> {
                try (var input = Files.newInputStream(path)) {
                    if (!Arrays.equals(input.readNBytes(5), "%PDF-".getBytes(StandardCharsets.US_ASCII))) {
                        throw invalidFormat();
                    }
                }
            }
            case HWP, DOC, PPT -> validateOle(path, format);
            case HWPX, DOCX, PPTX, XLSX -> validateZip(path, format);
            case MD, TXT -> validateText(path);
        }
    }

    // OLE 컨테이너 안에 해당 문서의 필수 스트림이 있는지 검사한다.
    private void validateOle(Path path, DocumentFormat format) {
        try (var ole = new POIFSFileSystem(path.toFile(), true)) {
            var root = ole.getRoot();
            if (format == DocumentFormat.HWP) {
                if (!root.hasEntry("FileHeader") || !root.hasEntry("DocInfo")
                        || !root.hasEntry("BodyText") || !root.getEntry("BodyText").isDirectoryEntry()) {
                    throw invalidFormat();
                }
                try (var header = root.createDocumentInputStream("FileHeader")) {
                    byte[] signature = "HWP Document File".getBytes(StandardCharsets.US_ASCII);
                    if (!Arrays.equals(header.readNBytes(signature.length), signature)) throw invalidFormat();
                }
            } else if (format == DocumentFormat.PPT) {
                // PowerPoint 97–2003의 CurrentUserAtom 헤더와 본문 스트림을 확인한다.
                try (var user = root.createDocumentInputStream("Current User");
                     var document = root.createDocumentInputStream("PowerPoint Document")) {
                    byte[] header = user.readNBytes(8);
                    if (header.length != 8 || header[2] != (byte) 0xF6 || header[3] != 0x0F
                            || document.readNBytes(8).length != 8) throw invalidFormat();
                }
            } else {
                if (!root.hasEntry("WordDocument") || (!root.hasEntry("0Table") && !root.hasEntry("1Table"))) {
                    throw invalidFormat();
                }
                try (var header = root.createDocumentInputStream("WordDocument")) {
                    if (header.read() != 0xEC || header.read() != 0xA5) throw invalidFormat();
                }
            }
        } catch (IOException | IllegalArgumentException | IllegalStateException | IndexOutOfBoundsException error) {
            // POI의 손상된 블록 체인 오류도 잘못된 업로드로 처리한다.
            throw invalidFormat();
        }
    }

    // 압축을 풀어 저장하지 않고 문서별 XML 종류를 확인한다.
    private void validateZip(Path path, DocumentFormat format) {
        try (var zip = new ZipFile(path.toFile())) {
            if (format != DocumentFormat.HWPX) {
                validateXmlRoot(zip, "[Content_Types].xml", "Types",
                        "http://schemas.openxmlformats.org/package/2006/content-types");
                validateXmlRoot(zip, "_rels/.rels", "Relationships",
                        "http://schemas.openxmlformats.org/package/2006/relationships");
                if (format == DocumentFormat.XLSX) {
                    String workbook = xlsxWorkbookPath(zip);
                    validateXmlRoot(zip, workbook, "workbook",
                            "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
                            "http://purl.oclc.org/ooxml/spreadsheetml/main");
                } else if (format == DocumentFormat.PPTX) {
                    validateXmlRoot(zip, "ppt/presentation.xml", "presentation",
                            "http://schemas.openxmlformats.org/presentationml/2006/main",
                            "http://purl.oclc.org/ooxml/presentationml/main");
                } else {
                    validateXmlRoot(zip, "word/document.xml", "document",
                            "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
                            "http://purl.oclc.org/ooxml/wordprocessingml/main");
                }
            } else {
                validateXmlRoot(zip, "Contents/content.hpf", "package", "http://www.idpf.org/2007/opf/");
                validateXmlRoot(zip, "Contents/header.xml", "head", "http://www.hancom.co.kr/hwpml/2011/head");
                validateXmlRoot(zip, "Contents/section0.xml", "sec", "http://www.hancom.co.kr/hwpml/2011/section");
            }
            if (format == DocumentFormat.HWPX) {
                var mimeEntry = zip.getEntry("mimetype");
                if (mimeEntry == null || mimeEntry.isDirectory()) throw invalidFormat();
                try (var input = zip.getInputStream(mimeEntry)) {
                    String mime = new String(input.readNBytes(64), StandardCharsets.US_ASCII).strip();
                    if (!mime.equals("application/hwp+zip")) throw invalidFormat();
                }
            }
        } catch (IOException | IllegalArgumentException error) {
            throw invalidFormat();
        }
    }

    // 패키지가 주 문서로 지정한 파트의 경로와 MIME을 함께 확인한다.
    private String xlsxWorkbookPath(ZipFile zip) throws IOException {
        var relationships = declarations(zip, "_rels/.rels", "Target",
                "http://schemas.openxmlformats.org/package/2006/relationships", reader -> {
                    if (!"Relationship".equals(reader.getLocalName())) return null;
                    String type = reader.getAttributeValue(null, "Type");
                    if (!"http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument".equals(type)
                            && !"http://purl.oclc.org/ooxml/officeDocument/relationships/officeDocument".equals(type)) return null;
                    String mode = reader.getAttributeValue(null, "TargetMode");
                    if (mode != null && !"Internal".equals(mode)) throw invalidFormat();
                    return "officeDocument";
                });
        String target = relationships.get("officeDocument");
        if (target == null) throw invalidFormat();
        URI part = URI.create("/").resolve(target).normalize();
        String path = part.getRawPath();
        if (part.isAbsolute() || part.getRawAuthority() != null || part.getRawQuery() != null
                || part.getRawFragment() != null || path == null || !path.startsWith("/")
                || path.startsWith("/../") || path.endsWith("/")) throw invalidFormat();

        String filename = path.substring(path.lastIndexOf('/') + 1);
        int dot = filename.lastIndexOf('.');
        String extension = dot < 0 ? null : filename.substring(dot + 1);
        var types = declarations(zip, "[Content_Types].xml", "ContentType",
                "http://schemas.openxmlformats.org/package/2006/content-types", reader -> switch (reader.getLocalName()) {
                    case "Override" -> samePartName(path, reader.getAttributeValue(null, "PartName")) ? "Override" : null;
                    case "Default" -> extension != null && extension.equalsIgnoreCase(reader.getAttributeValue(null, "Extension"))
                            ? "Default" : null;
                    default -> null;
                });
        String mime = types.getOrDefault("Override", types.get("Default"));
        if (!"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml".equals(mime)) throw invalidFormat();
        return path.substring(1);
    }

    // OPC 파트 이름은 ASCII 영문 대소문자만 구분하지 않는다.
    private static boolean samePartName(String path, String declaredPath) {
        if (declaredPath == null || path.length() != declaredPath.length()) return false;
        for (int i = 0; i < path.length(); i++) {
            if (asciiLower(path.charAt(i)) != asciiLower(declaredPath.charAt(i))) return false;
        }
        return true;
    }

    private static char asciiLower(char value) {
        return value >= 'A' && value <= 'Z' ? (char) (value + ('a' - 'A')) : value;
    }

    // 같은 대상의 중복 선언을 거절하고 압축 해제 후 실제 읽는 양도 제한한다.
    private Map<String, String> declarations(ZipFile zip, String entryName, String attribute, String namespace,
                                              Function<XMLStreamReader, String> keyFor) throws IOException {
        var entry = zip.getEntry(entryName);
        if (entry.getSize() > maxBytes) throw invalidFormat();
        try (var raw = zip.getInputStream(entry);
             var input = BoundedInputStream.builder().setInputStream(raw).setMaxCount(maxBytes)
                     .setPropagateClose(false).get()) {
            var reader = xmlFactory().createXMLStreamReader(input);
            try {
                var result = new HashMap<String, String>();
                int depth = 0;
                while (reader.hasNext()) {
                    int event = reader.next();
                    if (event == XMLStreamConstants.DTD || event == XMLStreamConstants.ENTITY_REFERENCE) throw invalidFormat();
                    if (event == XMLStreamConstants.END_ELEMENT) depth--;
                    if (event != XMLStreamConstants.START_ELEMENT) continue;
                    depth++;
                    if (depth != 2 || !namespace.equals(reader.getNamespaceURI())) continue;
                    String key = keyFor.apply(reader);
                    if (key == null) continue;
                    String value = reader.getAttributeValue(null, attribute);
                    if (value == null || value.isBlank() || result.putIfAbsent(key, value) != null) throw invalidFormat();
                }
                if (input.getCount() == maxBytes && raw.read() != -1) throw invalidFormat();
                return result;
            } finally {
                reader.close();
            }
        } catch (XMLStreamException error) {
            throw invalidFormat();
        }
    }

    private static XMLInputFactory xmlFactory() {
        var factory = XMLInputFactory.newDefaultFactory();
        factory.setProperty(XMLInputFactory.SUPPORT_DTD, false);
        factory.setProperty(XMLInputFactory.IS_SUPPORTING_EXTERNAL_ENTITIES, false);
        factory.setProperty(XMLConstants.ACCESS_EXTERNAL_DTD, "");
        factory.setXMLResolver((publicId, systemId, baseUri, namespace) -> {
            throw new XMLStreamException("외부 XML 참조는 허용하지 않습니다.");
        });
        return factory;
    }

    // 최대 64KiB에서 첫 태그·네임스페이스만 확인한다. 본문 전체를 파싱하지 않는다.
    private void validateXmlRoot(ZipFile zip, String name, String root, String... namespaces) throws IOException {
        var entry = zip.getEntry(name);
        if (entry == null || entry.isDirectory() || entry.getSize() <= 0) throw invalidFormat();
        try (var input = zip.getInputStream(entry)) {
            byte[] prefix = input.readNBytes(XML_PREFIX_LIMIT);
            var reader = xmlFactory().createXMLStreamReader(new ByteArrayInputStream(prefix));
            try {
                while (reader.hasNext()) {
                    int event = reader.next();
                    if (event == XMLStreamConstants.DTD || event == XMLStreamConstants.ENTITY_REFERENCE) {
                        throw invalidFormat();
                    }
                    if (event == XMLStreamConstants.START_ELEMENT) {
                        if (!root.equals(reader.getLocalName())
                                || !Arrays.asList(namespaces).contains(reader.getNamespaceURI())) {
                            throw invalidFormat();
                        }
                        return;
                    }
                }
                throw invalidFormat();
            } finally {
                reader.close();
            }
        } catch (XMLStreamException error) {
            throw invalidFormat();
        }
    }

    // TXT·MD는 UTF-8만 허용한다. 바이너리를 텍스트 확장자로 바꾼 경우도 거절한다.
    private void validateText(Path path) {
        var decoder = StandardCharsets.UTF_8.newDecoder()
                .onMalformedInput(CodingErrorAction.REPORT).onUnmappableCharacter(CodingErrorAction.REPORT);
        try (var reader = new InputStreamReader(Files.newInputStream(path), decoder)) {
            char[] buffer = new char[8192];
            int count;
            while ((count = reader.read(buffer)) != -1) {
                for (int i = 0; i < count; i++) {
                    char value = buffer[i];
                    if (Character.isISOControl(value) && value != '\n' && value != '\r' && value != '\t') {
                        throw invalidFormat();
                    }
                }
            }
        } catch (IOException error) {
            throw invalidFormat();
        }
    }

    private ResponseStatusException invalidFormat() {
        return new ResponseStatusException(HttpStatus.UNSUPPORTED_MEDIA_TYPE,
                "파일 내용과 확장자를 확인해 주세요. TXT·MD는 UTF-8만 지원합니다.");
    }
}
