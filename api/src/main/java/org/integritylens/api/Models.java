package org.integritylens.api;

import com.fasterxml.jackson.annotation.JsonInclude;
import java.time.Instant;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import tools.jackson.databind.JsonNode;

final class Models {
    record User(UUID id, String fullName, String role) {}

    record AssignmentRow(UUID id, UUID teacherId, String title, String token, long revision, Instant createdAt) {}

    record Progress(int completed, int failed) {}

    record AssignmentSummary(UUID id, String title, Instant createdAt, int submissionCount, Progress analysis) {}

    record Assignment(UUID id, String title, Instant createdAt, int submissionCount, Progress analysis,
                      String submissionUrl, List<UUID> sourceAssignmentIds) {}

    record Receipt(UUID submissionId, Instant submittedAt, int archiveSizeBytes) {}

    record SubmissionForm(String title, String teacherFullName, boolean canSubmit, Receipt currentSubmission,
                          ArchiveProperties limits) {}

    record ArchiveFile(UUID fileId, String relativePath, long sizeBytes) {}

    @JsonInclude(JsonInclude.Include.NON_NULL)
    record Reason(String code, String message, UUID fileId, String relativePath) {}

    record Score(String status, Double value, @JsonInclude(JsonInclude.Include.NON_NULL) Reason reason) {
        static Score ok(double value) {
            return new Score("ok", value, null);
        }

        static Score pending() {
            return new Score("pending", null, null);
        }

        static Score notApplicable() {
            return new Score("not_applicable", null, null);
        }

        static Score failed(String code) {
            return failed(code, null, null);
        }

        static Score failed(String code, UUID fileId, String path) {
            String message = switch (code) {
                case "NOT_PARSED" -> "Не удалось разобрать файл как Java-код.";
                case "PAIR_NOT_PARSED" -> "Не удалось сравнить работы из-за ошибки разбора Java.";
                case "NOT_PARSED_A" -> "Не удалось разобрать левый файл как Java-код.";
                case "NOT_PARSED_B" -> "Не удалось разобрать правый файл как Java-код.";
                case "NOT_PARSED_BOTH" -> "Не удалось разобрать оба файла как Java-код.";
                case "RUN_TIMEOUT" -> "Истекло время анализа.";
                default -> "Не удалось завершить анализ.";
            };
            return new Score("failed", null, new Reason(code, message, fileId, path));
        }
    }

    record SubmissionRow(UUID submissionId, UUID studentId, String fullName, Instant submittedAt,
                         Score similarity, Score ai) {}

    record SubmissionList(List<SubmissionRow> items, int page, int pageSize, int total) {}

    record SimilarWork(UUID submissionId, UUID assignmentId, String assignmentTitle, Score score) {}

    record SubmissionDetail(UUID submissionId, UUID studentId, String fullName, Instant submittedAt,
                            Score similarity, Score ai, JsonNode suspicious, List<SimilarWork> similar,
                            List<ArchiveFile> files, JsonNode emptyDirectories) {}

    record Fragment(JsonNode a, JsonNode b) {}

    record StructsimResult(Score score, List<Fragment> fragments, JsonNode details) {}

    record PairResult(UUID a, UUID b, Score score, Map<String, StructsimResult> methods,
                      List<ArchiveFile> filesA, List<ArchiveFile> filesB) {}
}
