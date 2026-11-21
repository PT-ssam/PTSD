package com.ptssam.backendapi.domain.projects.service;

import com.ptssam.backendapi.domain.projects.entity.DocumentFormat;
import org.apache.poi.poifs.filesystem.POIFSFileSystem;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.Arguments;
import org.junit.jupiter.params.provider.MethodSource;
import org.springframework.http.HttpStatus;
import org.springframework.util.unit.DataSize;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Mono;
import reactor.core.scheduler.Schedulers;
import reactor.test.StepVerifier;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.nio.charset.StandardCharsets;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.time.Duration;
import java.util.HexFormat;
import java.util.Arrays;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.stream.Stream;
import java.util.zip.ZipEntry;
import java.util.zip.ZipOutputStream;

import static org.assertj.core.api.Assertions.assertThat;

@DisplayName("[공통] 업로드 파일 검사 · 문서 형식·크기·내용 해시")
class DocumentFileInspectorTest {
    private static final Duration TIMEOUT = Duration.ofSeconds(5);
    private static final String INVALID_CONTENT = "파일 내용과 확장자를 확인해 주세요. TXT·MD는 UTF-8만 지원합니다.";
    private static final String INVALID_EXTENSION = "PDF, HWP, HWPX, DOC, DOCX, PPT, PPTX, XLSX, MD, TXT 파일만 업로드할 수 있습니다.";

    @TempDir Path directory;

    @ParameterizedTest(name = "{index}. {0}")
    @MethodSource("supportedFiles")
    @DisplayName("열 가지 형식의 최소 식별 구조 → 형식·전체 해시·정확한 크기 한도 확인")
    void recognizesBasicStructure(String label, String filename, byte[] content, DocumentFormat format) throws Exception {
        // 본문 파싱의 유효성 대신 업로드 단계의 기본 형식 식별만 검증한다.
        Path path = Files.write(directory.resolve("upload.bin"), content);
        var inspector = new DocumentFileInspector(DataSize.ofBytes(content.length));
        String expected = HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(content));
        // inspect 호출부터 논블로킹 스레드에서 실행해 BlockHound로 블로킹 여부 확인
        StepVerifier.create(Mono.defer(() -> inspector.inspect(path, filename)).subscribeOn(Schedulers.parallel()))
                .assertNext(file -> {
                    assertThat(file.format()).isEqualTo(format);
                    assertThat(file.size()).isEqualTo(content.length);
                    assertThat(file.sha256()).isEqualTo(expected);
                }).expectComplete().verify(TIMEOUT);
        assertThat(Files.readAllBytes(path)).isEqualTo(content);
    }

    static Stream<Arguments> supportedFiles() throws Exception {
        return Stream.of(
                Arguments.of("PDF · 대문자 확장자·버퍼 초과", "자료.PDF", utf8("%PDF-1.7\n" + "본문".repeat(5000)), DocumentFormat.PDF),
                Arguments.of("HWP · OLE 필수 스트림", "자료.hwp", ole(true, true, true), DocumentFormat.HWP),
                Arguments.of("HWPX · ZIP 필수 항목", "자료.hwpx", zip(hwpxEntries()), DocumentFormat.HWPX),
                Arguments.of("DOC · OLE 0Table", "자료.doc", ole(false, true, true), DocumentFormat.DOC),
                Arguments.of("DOCX · ZIP 필수 항목", "자료.docx", zip(docxEntries()), DocumentFormat.DOCX),
                Arguments.of("PPT · OLE 발표 문서", "자료.PPT", ppt(true), DocumentFormat.PPT),
                Arguments.of("PPTX · 발표 문서", "자료.PPTX", zip(pptxEntries()), DocumentFormat.PPTX),
                Arguments.of("XLSX · 두 시트 통합문서", "자료.XLSX",
                        new org.springframework.core.io.ClassPathResource("fixtures/project-document.xlsx").getContentAsByteArray(),
                        DocumentFormat.XLSX),
                Arguments.of("MD · UTF-8 한글·탭·개행", "자료.Md", utf8("# 제목\r\n\t본문\n"), DocumentFormat.MD),
                Arguments.of("TXT · UTF-8 한글·버퍼 초과", "자료.txt", utf8("한글\t본문\r\n".repeat(3000)), DocumentFormat.TXT));
    }

    @Test
    @DisplayName("DOCX Strict 문서 namespace → 기본 형식 식별 성공")
    void acceptsStrictDocxNamespace() throws Exception {
        var entries = new LinkedHashMap<>(docxEntries());
        entries.put("word/document.xml", "<w:document xmlns:w=\"http://purl.oclc.org/ooxml/wordprocessingml/main\"/>");
        recognizesBasicStructure("Strict DOCX", "strict.docx", zip(entries), DocumentFormat.DOCX);
    }

    @Test
    @DisplayName("PPTX Strict 네임스페이스 → 발표 문서로 식별")
    void acceptsStrictPptxNamespace() throws Exception {
        var entries = pptxEntries();
        entries.put("ppt/presentation.xml", "<presentation xmlns=\"http://purl.oclc.org/ooxml/presentationml/main\"/>");
        recognizesBasicStructure("Strict PPTX", "strict.pptx", zip(entries), DocumentFormat.PPTX);
    }

    @ParameterizedTest(name = "{index}. {0}")
    @MethodSource("largeXmlFiles")
    @DisplayName("첫 루트가 prefix 안에 있으면 XML 본문이 64KiB를 넘어도 허용")
    void acceptsLargeXmlBodyAfterRoot(String label, String filename, byte[] content, DocumentFormat format) throws Exception {
        // 64KiB는 루트 식별용 읽기 상한이다. XML 전체 길이 제한이나 본문 파싱 검사가 아니다.
        recognizesBasicStructure(label, filename, content, format);
    }

    static Stream<Arguments> largeXmlFiles() throws Exception {
        var docx = new LinkedHashMap<>(docxEntries());
        docx.put("word/document.xml", "<document xmlns=\"http://schemas.openxmlformats.org/wordprocessingml/2006/main\">"
                + "본문".repeat(40000) + "</document>");
        var hwpx = new LinkedHashMap<>(hwpxEntries());
        hwpx.put("Contents/section0.xml", "<sec xmlns=\"http://www.hancom.co.kr/hwpml/2011/section\">"
                + "본문".repeat(40000) + "</sec>");
        return Stream.of(
                Arguments.of("DOCX 큰 XML 본문", "large.docx", zip(docx), DocumentFormat.DOCX),
                Arguments.of("HWPX 큰 XML 본문", "large.hwpx", zip(hwpx), DocumentFormat.HWPX));
    }

    @ParameterizedTest(name = "{index}. {0}")
    @MethodSource("invalidXmlFiles")
    @DisplayName("ZIP 내부 XML 식별 실패 → 415 반환")
    void rejectsInvalidXmlRoots(String label, String filename, byte[] content) throws Exception {
        rejectsInvalidFiles(label, filename, content, content.length, HttpStatus.UNSUPPORTED_MEDIA_TYPE, INVALID_CONTENT);
    }

    static Stream<Arguments> invalidXmlFiles() throws Exception {
        var cases = Stream.<Arguments>builder();
        for (String entry : docxEntries().keySet()) {
            for (String invalid : new String[]{"not XML", "<wrong/>",
                    docxEntries().get(entry).replace("http://schemas.openxmlformats.org", "urn:wrong"),
                    "<!DOCTYPE document>" + docxEntries().get(entry),
                    "<!DOCTYPE document [<!ENTITY forbidden 'value'>]>" + docxEntries().get(entry),
                    "<!DOCTYPE document SYSTEM 'file:///nonexistent-ptsd-entity'>" + docxEntries().get(entry),
                    " ".repeat(64 * 1024 + 1) + docxEntries().get(entry)}) {
                var entries = new LinkedHashMap<>(docxEntries());
                entries.put(entry, invalid);
                cases.add(Arguments.of("DOCX 루트·namespace·DTD·길이 위반: " + entry, "a.docx", zip(entries)));
            }
        }
        // HWPX 각 XML 항목도 단순히 존재하는 것만으로 허용해서는 안 된다.
        for (String entry : new String[]{"Contents/content.hpf", "Contents/header.xml", "Contents/section0.xml"}) {
            String valid = hwpxEntries().get(entry);
            for (String invalid : new String[]{"arbitrary bytes", "<wrong/>",
                    valid.replace("http://", "urn:wrong:"),
                    "<!DOCTYPE forbidden [<!ENTITY forbidden 'value'>]>" + valid,
                    " ".repeat(64 * 1024 + 1) + valid}) {
                var entries = new LinkedHashMap<>(hwpxEntries());
                entries.put(entry, invalid);
                cases.add(Arguments.of("HWPX 루트·namespace·DTD·길이 위반: " + entry, "a.hwpx", zip(entries)));
            }
        }
        var pptx = pptxEntries();
        pptx.put("ppt/presentation.xml", "<slide xmlns=\"http://schemas.openxmlformats.org/presentationml/2006/main\"/>");
        cases.add(Arguments.of("PPTX 발표 문서 루트 불일치", "wrong-root.pptx", zip(pptx)));
        pptx.put("ppt/presentation.xml", "<presentation xmlns=\"urn:wrong\"/>");
        cases.add(Arguments.of("PPTX 발표 문서 네임스페이스 불일치", "wrong-namespace.pptx", zip(pptx)));
        var missingOpfSlash = new LinkedHashMap<>(hwpxEntries());
        missingOpfSlash.put("Contents/content.hpf", "<package xmlns=\"http://www.idpf.org/2007/opf\"/>");
        cases.add(Arguments.of("HWPX OPF namespace 끝 슬래시 누락", "a.hwpx", zip(missingOpfSlash)));
        return cases.build();
    }

    @Test
    @DisplayName("DOC의 대체 테이블 스트림 1Table → 식별 성공")
    void acceptsDocWithOneTable() throws Exception {
        byte[] content;
        try (var ole = new POIFSFileSystem(); var output = new ByteArrayOutputStream()) {
            ole.getRoot().createDocument("WordDocument", new ByteArrayInputStream(new byte[]{(byte) 0xEC, (byte) 0xA5}));
            ole.getRoot().createDocument("1Table", new ByteArrayInputStream(new byte[]{1}));
            ole.writeFilesystem(output);
            content = output.toByteArray();
        }
        recognizesBasicStructure("DOC 1Table", "자료.doc", content, DocumentFormat.DOC);
    }

    @ParameterizedTest(name = "{index}. {0}")
    @MethodSource("invalidFiles")
    @DisplayName("확장자·컨테이너·텍스트·크기 위반 → 상태 코드·오류 메시지 확인")
    void rejectsInvalidFiles(String label, String filename, byte[] content, long maxBytes,
                             HttpStatus status, String reason) throws Exception {
        Path path = Files.write(directory.resolve("upload.bin"), content);
        var inspector = new DocumentFileInspector(DataSize.ofBytes(maxBytes));
        StepVerifier.create(Mono.defer(() -> inspector.inspect(path, filename)).subscribeOn(Schedulers.parallel()))
                .expectErrorSatisfies(error -> {
                    assertThat(error).isInstanceOf(ResponseStatusException.class);
                    var response = (ResponseStatusException) error;
                    assertThat(response.getStatusCode()).isEqualTo(status);
                    assertThat(response.getReason()).isEqualTo(reason);
                }).verify(TIMEOUT);
        assertThat(Files.readAllBytes(path)).isEqualTo(content);
    }

    static Stream<Arguments> invalidFiles() throws Exception {
        var missingDocx = new LinkedHashMap<>(docxEntries());
        missingDocx.remove("word/document.xml");
        var emptyDocx = new LinkedHashMap<>(docxEntries());
        emptyDocx.put("word/document.xml", "");
        var wrongHwpx = new LinkedHashMap<>(hwpxEntries());
        wrongHwpx.put("mimetype", "application/zip");
        return Stream.of(
                invalid("XLSX 확장자의 DOCX", "a.xlsx", zip(docxEntries())),
                invalid("XLSX로 바꾼 매크로 통합문서", "a.xlsx", workbook("application/vnd.ms-excel.sheet.macroEnabled.main+xml")),
                invalid("XLSX로 바꾼 템플릿", "a.xlsx", workbook("application/vnd.openxmlformats-officedocument.spreadsheetml.template.main+xml")),
                invalid("PPTX 확장자의 DOCX", "a.pptx", zip(docxEntries())),
                invalid("PPT 확장자의 DOC", "a.ppt", ole(false, true, true)),
                invalid("PPT 사용자 레코드 식별자 오류", "wrong.ppt", ppt(false)),
                invalid("빈 PDF", "a.pdf", new byte[0]),
                invalid("빈 텍스트", "a.txt", new byte[0]),
                invalid("잘린 PDF 시그니처", "a.pdf", utf8("%PDF")),
                invalid("PDF 확장자의 일반 텍스트", "a.pdf", utf8("hello")),
                invalid("DOC 확장자의 HWP", "a.doc", ole(true, true, true)),
                invalid("HWP 확장자의 DOC", "a.hwp", ole(false, true, true)),
                invalid("DOCX 확장자의 HWPX", "a.docx", zip(hwpxEntries())),
                invalid("HWPX 확장자의 DOCX", "a.hwpx", zip(docxEntries())),
                invalid("DOCX 확장자의 OLE", "a.docx", ole(false, true, true)),
                invalid("DOC 확장자의 ZIP", "a.doc", zip(docxEntries())),
                invalid("OLE 디렉터리 FAT 순환 체인", "a.doc", cyclicOleDirectory()),
                invalid("잘린 OLE 헤더", "a.doc", Arrays.copyOf(ole(false, true, true), 64)),
                invalid("OLE 헤더만 남고 섹터 누락", "a.hwp", Arrays.copyOf(ole(true, true, true), 512)),
                invalid("손상된 ZIP", "a.docx", new byte[]{0x50, 0x4B, 3, 4}),
                invalid("DOCX 필수 항목 누락", "a.docx", zip(missingDocx)),
                invalid("DOCX 필수 항목이 비어 있음", "a.docx", zip(emptyDocx)),
                invalid("HWPX MIME 불일치", "a.hwpx", zip(wrongHwpx)),
                invalid("HWP 본문 디렉터리 누락", "a.hwp", ole(true, false, true)),
                invalid("HWP 헤더 불일치", "a.hwp", ole(true, true, false)),
                invalid("DOC 테이블 누락", "a.doc", ole(false, false, true)),
                invalid("DOC 헤더 불일치", "a.doc", ole(false, true, false)),
                invalid("TXT 잘못된 UTF-8", "a.txt", new byte[]{(byte) 0xC3, 0x28}),
                invalid("MD 잘린 UTF-8", "a.md", new byte[]{(byte) 0xE3, (byte) 0x81}),
                invalid("TXT NUL 제어 문자", "a.txt", utf8("본문\u0000")),
                invalid("MD 버퍼 뒤 제어 문자", "a.md", utf8("a".repeat(20000) + "\u0007")),
                Arguments.of("미지원 확장자", "a.exe", utf8("%PDF-test"), 100L, HttpStatus.UNSUPPORTED_MEDIA_TYPE, INVALID_EXTENSION),
                Arguments.of("확장자 없음", "document", utf8("hello"), 100L, HttpStatus.UNSUPPORTED_MEDIA_TYPE, INVALID_EXTENSION),
                Arguments.of("이중 확장자 마지막 값 검사", "a.pdf.exe", utf8("%PDF-test"), 100L, HttpStatus.UNSUPPORTED_MEDIA_TYPE, INVALID_EXTENSION),
                Arguments.of("한 바이트 크기 초과", "a.pdf", utf8("%PDF-1.7"), 7L, HttpStatus.CONTENT_TOO_LARGE, "파일 크기 제한을 초과했습니다."),
                Arguments.of("크기 초과는 형식 검사보다 우선", "a.txt", new byte[]{0, 0}, 1L, HttpStatus.CONTENT_TOO_LARGE, "파일 크기 제한을 초과했습니다."));
    }

    private static Arguments invalid(String label, String filename, byte[] content) {
        return Arguments.of(label, filename, content, (long) content.length, HttpStatus.UNSUPPORTED_MEDIA_TYPE, INVALID_CONTENT);
    }

    private static byte[] utf8(String value) { return value.getBytes(StandardCharsets.UTF_8); }

    // POIFS·ZIP의 최소 식별 구조이며 실제 편집기/AI 파서용 완전한 문서가 아니다.
    private static byte[] ole(boolean hwp, boolean structure, boolean signature) throws Exception {
        try (var ole = new POIFSFileSystem(); var output = new ByteArrayOutputStream()) {
            var root = ole.getRoot();
            if (hwp) {
                root.createDocument("FileHeader", new ByteArrayInputStream(utf8(signature ? "HWP Document File" : "invalid")));
                root.createDocument("DocInfo", new ByteArrayInputStream(new byte[]{1}));
                if (structure) root.createDirectory("BodyText");
            } else {
                root.createDocument("WordDocument", new ByteArrayInputStream(signature ? new byte[]{(byte) 0xEC, (byte) 0xA5} : new byte[]{0, 0}));
                if (structure) root.createDocument("0Table", new ByteArrayInputStream(new byte[]{1}));
            }
            ole.writeFilesystem(output);
            return output.toByteArray();
        }
    }

    private static byte[] cyclicOleDirectory() throws Exception {
        byte[] content = ole(false, true, true);
        var bytes = ByteBuffer.wrap(content).order(ByteOrder.LITTLE_ENDIAN);
        int sectorSize = 1 << Short.toUnsignedInt(bytes.getShort(30));
        int directorySector = bytes.getInt(48);
        int firstFatSector = bytes.getInt(76);
        // 작은 POIFS fixture의 디렉터리 체인을 자기 자신으로 연결해 순환 손상을 만든다.
        // POI 예외 타입 자체 대신 외부 계약인 415 변환을 검증한다.
        int fatEntry = (firstFatSector + 1) * sectorSize + directorySector * Integer.BYTES;
        bytes.putInt(fatEntry, directorySector);
        return content;
    }

    private static Map<String, String> docxEntries() {
        return Map.of("[Content_Types].xml", "<Types xmlns=\"http://schemas.openxmlformats.org/package/2006/content-types\"/>", "_rels/.rels", "<Relationships xmlns=\"http://schemas.openxmlformats.org/package/2006/relationships\"/>", "word/document.xml", "<document xmlns=\"http://schemas.openxmlformats.org/wordprocessingml/2006/main\"/>");
    }

    private static byte[] ppt(boolean validHeader) throws Exception {
        try (var ole = new POIFSFileSystem(); var output = new ByteArrayOutputStream()) {
            byte[] currentUser = {0, 0, (byte) (validHeader ? 0xF6 : 0), 0x0F, 0, 0, 0, 0};
            ole.getRoot().createDocument("Current User", new ByteArrayInputStream(currentUser));
            ole.getRoot().createDocument("PowerPoint Document", new ByteArrayInputStream(new byte[8]));
            ole.writeFilesystem(output);
            return output.toByteArray();
        }
    }

    private static byte[] workbook(String mainType) throws Exception {
        return zip(workbookEntries(mainType, "xl/workbook.xml"));
    }

    private static Map<String, String> workbookEntries(String mainType, String path) {
        var entries = new LinkedHashMap<String, String>();
        entries.put("_rels/.rels", """
                <Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
                  <Relationship Id="rId1" Type="http://purl.oclc.org/ooxml/officeDocument/relationships/officeDocument" Target="%s"/>
                </Relationships>
                """.formatted(path));
        entries.put("[Content_Types].xml", """
                <Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
                  <Override PartName="/%s" ContentType="%s"/>
                </Types>
                """.formatted(path, mainType));
        entries.put(path, "<workbook xmlns=\"http://purl.oclc.org/ooxml/spreadsheetml/main\"/>");
        return entries;
    }

    @Test
    @DisplayName("기본 경로 밖에 있는 Strict 통합문서 → 주 문서 관계를 따라 식별")
    void acceptsWorkbookAtAlternatePath() throws Exception {
        var entries = workbookEntries("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml", "custom/book.xml");
        recognizesBasicStructure("다른 경로", "자료.xlsx", zip(entries), DocumentFormat.XLSX);
    }

    @Test
    @DisplayName("엑셀 파트가 있지만 주 문서가 워드인 파일 → 415")
    void rejectsWordWithWorkbookPart() throws Exception {
        var entries = workbookEntries("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml", "xl/workbook.xml");
        entries.put("word/document.xml", docxEntries().get("word/document.xml"));
        entries.compute("_rels/.rels", (key, xml) -> xml.replace("xl/workbook.xml", "word/document.xml"));
        rejectsInvalidXmlRoots("워드 주 문서", "자료.xlsx", zip(entries));
    }

    private static final String XLSX_MAIN = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml";
    private static final String MACRO_MAIN = "application/vnd.ms-excel.sheet.macroEnabled.main+xml";

    @ParameterizedTest(name = "{0}")
    @MethodSource("workbookMimeCases")
    @DisplayName("통합문서의 MIME 선언 → 개별 파트 우선, 없으면 확장자 기본값 적용")
    void resolvesWorkbookMime(String label, String defaultMime, String overrideMime, String partName, boolean allowed) throws Exception {
        var entries = workbookEntries(XLSX_MAIN, "custom/book.xml");
        String declarations = "<Default Extension=\"XML\" ContentType=\"" + defaultMime + "\"/>";
        if (overrideMime != null) {
            declarations = "<Override PartName=\"" + partName + "\" ContentType=\"" + overrideMime + "\"/>" + declarations;
        }
        entries.put("[Content_Types].xml", "<Types xmlns=\"http://schemas.openxmlformats.org/package/2006/content-types\">"
                + declarations + "</Types>");
        byte[] bytes = zip(entries);
        if (allowed) recognizesBasicStructure(label, "자료.xlsx", bytes, DocumentFormat.XLSX);
        else rejectsInvalidXmlRoots(label, "자료.xlsx", bytes);
    }

    static Stream<Arguments> workbookMimeCases() {
        return Stream.of(
                Arguments.of("기본 선언만 있는 통합문서 허용", XLSX_MAIN, null, null, true),
                Arguments.of("기본 선언만 있는 매크로 문서 거절", MACRO_MAIN, null, null, false),
                Arguments.of("개별 선언이 통합문서면 허용", MACRO_MAIN, XLSX_MAIN, "/custom/book.xml", true),
                Arguments.of("개별 선언이 매크로 문서면 거절", XLSX_MAIN, MACRO_MAIN, "/custom/book.xml", false),
                Arguments.of("대소문자가 다른 매크로 개별 선언 우선 → 거절", XLSX_MAIN, MACRO_MAIN, "/custom/Book.xml", false),
                Arguments.of("대소문자가 다른 통합문서 개별 선언 우선 → 허용", MACRO_MAIN, XLSX_MAIN, "/custom/Book.xml", true));
    }

    @ParameterizedTest(name = "{0}")
    @org.junit.jupiter.params.provider.ValueSource(strings = {"_rels/.rels", "[Content_Types].xml"})
    @DisplayName("ZIP에 기록된 크기가 작아도 실제 XML 읽기 상한 적용 → 경계값 허용·1바이트 초과 거절")
    void enforcesInflatedXmlLimit(String entryName) throws Exception {
        var entries = workbookEntries(XLSX_MAIN, "xl/workbook.xml");
        int limit = 4096;
        for (int size : new int[]{limit, limit + 1}) {
            String xml = entries.get(entryName).stripTrailing();
            entries.put(entryName, xml + " ".repeat(size - utf8(xml).length));
            byte[] bytes = zip(entries);
            // 중앙 디렉터리에 작은 크기를 기록해 헤더 검사와 실제 스트림 검사를 구분한다.
            var header = ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN);
            int offset = header.getInt(bytes.length - 6);
            while (header.getInt(offset) == 0x02014b50) {
                int length = Short.toUnsignedInt(header.getShort(offset + 28));
                if (entryName.equals(new String(bytes, offset + 46, length, StandardCharsets.UTF_8))) {
                    header.putInt(offset + 24, 128);
                    break;
                }
                offset += 46 + length + Short.toUnsignedInt(header.getShort(offset + 30))
                        + Short.toUnsignedInt(header.getShort(offset + 32));
            }
            var inspector = new DocumentFileInspector(DataSize.ofBytes(limit));
            Path path = Files.write(directory.resolve("자료.xlsx"), bytes);
            if (size == limit) {
                StepVerifier.create(inspector.inspect(path, "자료.xlsx"))
                        .expectNextMatches(file -> file.format() == DocumentFormat.XLSX).verifyComplete();
            } else {
                rejectsInvalidFiles(entryName, "자료.xlsx", bytes, limit, HttpStatus.UNSUPPORTED_MEDIA_TYPE, INVALID_CONTENT);
            }
        }
    }

    private static Map<String, String> pptxEntries() {
        var entries = new LinkedHashMap<>(docxEntries());
        entries.remove("word/document.xml");
        entries.put("ppt/presentation.xml", "<presentation xmlns=\"http://schemas.openxmlformats.org/presentationml/2006/main\"/>");
        return entries;
    }

    private static Map<String, String> hwpxEntries() {
        return Map.of("mimetype", "application/hwp+zip", "Contents/content.hpf", "<package xmlns=\"http://www.idpf.org/2007/opf/\"/>",
                "Contents/header.xml", "<head xmlns=\"http://www.hancom.co.kr/hwpml/2011/head\"/>", "Contents/section0.xml", "<sec xmlns=\"http://www.hancom.co.kr/hwpml/2011/section\"/>");
    }

    private static byte[] zip(Map<String, String> entries) throws Exception {
        var output = new ByteArrayOutputStream();
        try (var zip = new ZipOutputStream(output)) {
            for (var entry : entries.entrySet()) {
                zip.putNextEntry(new ZipEntry(entry.getKey()));
                zip.write(utf8(entry.getValue()));
                zip.closeEntry();
            }
        }
        return output.toByteArray();
    }
}
