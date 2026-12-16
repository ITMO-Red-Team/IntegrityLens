package org.integritylens.api;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.List;
import java.util.zip.ZipEntry;
import java.util.zip.ZipOutputStream;
import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockMultipartFile;
import org.springframework.mock.web.MockMultipartHttpServletRequest;

import static org.junit.jupiter.api.Assertions.*;

class SubmissionArchiveTest {
    private static final ArchiveProperties LIMITS = new ArchiveProperties(10000, 140, 80, 5, 2);

    @Test
    void preservesPathsEmptyDirectoriesAndOriginalBytes() throws Exception {
        byte[] zip = zip("src/", "src/Я.java", "other/Я.java", "empty/");
        var archive = read(zip);
        assertArrayEquals(zip, archive.bytes());
        assertEquals(List.of("empty"), archive.emptyDirectories());
        assertEquals(List.of("src/Я.java", "other/Я.java"),
                archive.files().stream().map(SubmissionArchive.Source::path).toList());
        assertNotEquals(archive.files().getFirst().id(), archive.files().getLast().id());
        assertArrayEquals(content(), archive.files().getFirst().bytes());
    }

    @Test
    void rejectsInvalidContentAndPaths() throws Exception {
        rejected("INVALID_ARCHIVE", new byte[]{1, 2});
        rejected("INVALID_ARCHIVE", Arrays.copyOf(zip("Main.java"), 60));
        rejected("INVALID_ARCHIVE_CONTENT", zip("src/Main.java", "README.md"));
        rejected("EMPTY_ARCHIVE", zip("empty/"));
        rejected("EMPTY_ARCHIVE", zip("Empty.java"));
        rejected("INVALID_UTF8", zip("Main.java", "Invalid.java"));
        for (String path : List.of("../Main.java", "/Main.java", "a//b.java", "a/./b.java", "C:\\b.java")) {
            rejected("INVALID_ARCHIVE_PATH", zip(path));
        }
        rejected("INVALID_ARCHIVE_PATH", zip("é.java", "e\u0301.java"));
        rejected("INVALID_ARCHIVE_PATH", zip("a.java/b.java", "a.java"));
    }

    @Test
    void enforcesAllLimits() throws Exception {
        rejected("ARCHIVE_TOO_LARGE", new byte[10001]);
        rejected("ARCHIVE_LIMIT_EXCEEDED", zip("a/b/c/Main.java"));
        rejected("ARCHIVE_LIMIT_EXCEEDED", zip("1/", "2/", "3/", "4/", "5/", "6.java"));
        rejected("ARCHIVE_LIMIT_EXCEEDED", zip("Large.java"));
        rejected("ARCHIVE_LIMIT_EXCEEDED", zip("A.java", "B.java", "C.java"));
        read(zip("A.java", "Empty.java"));
    }

    @Test
    void acceptsExactLimitsAndRejectsAnExtraByte() throws Exception {
        byte[] zip = zip("src/Main.java");
        var request = new MockMultipartHttpServletRequest();
        request.addFile(new MockMultipartFile("file", "work.zip", "application/zip", zip));
        int size = content().length;
        var limits = new ArchiveProperties(zip.length, size, size, 1, 1);
        assertArrayEquals(zip, SubmissionArchive.read(request, limits).bytes());
        var smaller = new ArchiveProperties(zip.length - 1, size, size, 1, 1);
        assertEquals(413, assertThrows(ApiException.class, () -> SubmissionArchive.read(request, smaller)).status);
        request.addFile(new MockMultipartFile("file", "other.zip", "application/zip", zip));
        assertEquals("MULTIPLE_FILES", assertThrows(ApiException.class,
                () -> SubmissionArchive.read(request, limits)).code);
    }

    private static byte[] content() {
        return "// Пример с ошибкой синтаксиса\r\nclass {".getBytes(StandardCharsets.UTF_8);
    }

    private static byte[] zip(String... names) throws IOException {
        var buffer = new ByteArrayOutputStream();
        try (var out = new ZipOutputStream(buffer)) {
            for (String name : names) {
                out.putNextEntry(new ZipEntry(name));
                if (!name.endsWith("/") && !name.equals("Empty.java")) {
                    out.write(switch (name) {
                        case "Invalid.java" -> new byte[]{(byte) 0xff};
                        case "Large.java" -> new byte[81];
                        default -> content();
                    });
                }
                out.closeEntry();
            }
        }
        return buffer.toByteArray();
    }

    private static SubmissionArchive read(byte[] zip) throws IOException {
        var request = new MockMultipartHttpServletRequest();
        request.addFile(new MockMultipartFile("file", "work.zip", "application/zip", zip));
        return SubmissionArchive.read(request, LIMITS);
    }

    private static void rejected(String code, byte[] zip) {
        assertEquals(code, assertThrows(ApiException.class, () -> read(zip)).code);
    }
}
