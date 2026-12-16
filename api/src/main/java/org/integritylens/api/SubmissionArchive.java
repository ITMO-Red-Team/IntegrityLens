package org.integritylens.api;

import jakarta.servlet.http.HttpServletRequest;
import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.charset.CharacterCodingException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.text.Normalizer;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.HexFormat;
import java.util.List;
import java.util.TreeSet;
import java.util.UUID;
import java.util.zip.CRC32;
import java.util.zip.ZipFile;
import org.springframework.web.multipart.MultipartHttpServletRequest;

record SubmissionArchive(byte[] bytes, List<Source> files, List<String> emptyDirectories) {
    record Source(UUID id, String path, byte[] bytes) {
        String key(UUID submission) {
            return "submissions/" + submission + "/files/" + id + ".java";
        }
    }

    static String hash(byte[] bytes) {
        return HexFormat.of().formatHex(Secrets.sha256(bytes));
    }

    static SubmissionArchive read(HttpServletRequest request, ArchiveProperties limits) throws IOException {
        if (!(request instanceof MultipartHttpServletRequest multipart)) {
            throw required();
        }
        var uploads = multipart.getMultiFileMap();
        if (uploads.values().stream().mapToInt(List::size).sum() > 1) {
            throw new ApiException(422, "MULTIPLE_FILES", "Можно отправить только один архив.");
        }
        var file = multipart.getFile("file");
        if (file == null) {
            throw required();
        }
        if (!multipart.getParameterMap().isEmpty()) {
            throw ApiException.invalid("Допускается только поле file.");
        }
        if (file.getSize() > limits.maxArchiveSizeBytes()) {
            throw tooLarge();
        }
        if (file.getOriginalFilename() == null || !file.getOriginalFilename().endsWith(".zip")) {
            throw new ApiException(422, "INVALID_ARCHIVE", "Допускается только ZIP-архив.");
        }
        byte[] bytes = file.getBytes();
        // ZipFile requires a central directory and rejects truncated archives
        var path = Files.createTempFile("submission-", ".zip");
        try {
            Files.write(path, bytes);
            try (var zip = new ZipFile(path.toFile())) {
                return extract(zip, bytes, limits);
            } catch (IOException | IllegalArgumentException ex) {
                throw new ApiException(422, "INVALID_ARCHIVE", "Не удалось прочитать ZIP-архив.");
            }
        } finally {
            Files.deleteIfExists(path);
        }
    }

    private static SubmissionArchive extract(ZipFile zip, byte[] bytes, ArchiveProperties limits) throws IOException {
        if (zip.size() > limits.maxEntries()) {
            throw limit("Слишком много записей в архиве.");
        }
        var files = new ArrayList<Source>();
        var paths = new HashSet<String>();
        var parents = new HashSet<String>();
        var directories = new TreeSet<String>();
        int remaining = limits.maxUncompressedSizeBytes();
        var entries = zip.entries();
        while (entries.hasMoreElements()) {
            var entry = entries.nextElement();
            String path = Normalizer.normalize(entry.getName(), Normalizer.Form.NFC);
            if (entry.isDirectory()) {
                path = path.substring(0, path.length() - 1);
            }
            if (path.contains("\\") || path.contains(":") || path.indexOf(0) >= 0
                    || path.getBytes(StandardCharsets.UTF_8).length > 2048 || !paths.add(path)) {
                throw invalidPath();
            }
            var parts = path.split("/", -1);
            if (parts.length - (entry.isDirectory() ? 0 : 1) > limits.maxDepth()) {
                throw limit("Превышена глубина вложенности.");
            }
            for (String part : parts) {
                if (part.isEmpty() || part.equals(".") || part.equals("..")) {
                    throw invalidPath();
                }
            }
            for (int i = path.indexOf('/'); i >= 0; i = path.indexOf('/', i + 1)) {
                parents.add(path.substring(0, i));
            }
            if (entry.isDirectory() && entry.getSize() == 0) {
                directories.add(path);
                continue;
            }
            if (!path.endsWith(".java") || entry.isDirectory()) {
                throw new ApiException(422, "INVALID_ARCHIVE_CONTENT", "Разрешены только каталоги и файлы .java.");
            }
            int allowed = Math.min(remaining, limits.maxFileSizeBytes());
            byte[] data;
            try (var input = zip.getInputStream(entry)) {
                data = input.readNBytes(allowed);
                if (input.read() != -1) {
                    throw limit("Превышен размер файла или суммарный объём распаковки.");
                }
            }
            var crc = new CRC32();
            crc.update(data);
            if (data.length != entry.getSize() || crc.getValue() != entry.getCrc()) {
                throw new IOException("Invalid ZIP entry");
            }
            try {
                StandardCharsets.UTF_8.newDecoder().decode(ByteBuffer.wrap(data));
            } catch (CharacterCodingException ex) {
                throw new ApiException(422, "INVALID_UTF8", "Исходники должны быть в кодировке UTF-8.");
            }
            remaining -= data.length;
            files.add(new Source(UUID.randomUUID(), path, data));
        }
        if (files.stream().anyMatch(file -> parents.contains(file.path()))) {
            throw invalidPath();
        }
        if (remaining == limits.maxUncompressedSizeBytes()) {
            throw new ApiException(422, "EMPTY_ARCHIVE", "Нужен хотя бы один непустой Java-исходник.");
        }
        directories.removeAll(parents);
        return new SubmissionArchive(bytes, files, List.copyOf(directories));
    }

    private static ApiException invalidPath() {
        return new ApiException(422, "INVALID_ARCHIVE_PATH", "Недопустимый или повторяющийся путь в архиве.");
    }

    private static ApiException limit(String message) {
        return new ApiException(422, "ARCHIVE_LIMIT_EXCEEDED", message);
    }

    static ApiException required() {
        return new ApiException(422, "FILE_REQUIRED", "Выберите архив.");
    }

    static ApiException tooLarge() {
        return new ApiException(413, "ARCHIVE_TOO_LARGE", "Превышен допустимый размер ZIP-архива.");
    }
}
