package org.integritylens.api;

import jakarta.servlet.http.HttpServletRequest;
import java.io.IOException;
import java.util.ArrayList;
import java.util.UUID;
import java.util.concurrent.Semaphore;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.support.TransactionTemplate;
import tools.jackson.databind.ObjectMapper;

import static org.integritylens.api.Models.Receipt;
import static org.integritylens.api.Models.SubmissionForm;

@Service
class Submissions {
    private final JdbcTemplate jdbc;
    private final TransactionTemplate transactions;
    private final Assignments assignments;
    private final AnalysisQueue queue;
    private final ObjectStorage storage;
    private final ArchiveProperties limits;
    private final ObjectMapper json;
    private final Semaphore uploads = new Semaphore(2);

    Submissions(JdbcTemplate jdbc, TransactionTemplate transactions, Assignments assignments, AnalysisQueue queue,
                ObjectStorage storage, ArchiveProperties limits, ObjectMapper json) {
        this.jdbc = jdbc;
        this.transactions = transactions;
        this.assignments = assignments;
        this.queue = queue;
        this.storage = storage;
        this.limits = limits;
        this.json = json;
    }

    SubmissionForm form(String token, UUID student) {
        return jdbc.query("""
                select a.title, teacher.full_name, coalesce(slot.can_submit, true) as can_submit,
                    s.id as submission_id, s.submitted_at, s.archive_size_bytes
                from assignments a join users teacher on teacher.id = a.teacher_id
                left join submission_slots slot on slot.assignment_id = a.id and slot.student_id = ?
                left join submissions s on s.id = slot.current_submission_id
                where a.submission_token = ? and a.deleted_at is null
                """, (rs, index) -> {
            UUID current = rs.getObject("submission_id", UUID.class);
            var receipt = current == null ? null : new Receipt(current, Inputs.instant(rs, "submitted_at"),
                    rs.getInt("archive_size_bytes"));
            return new SubmissionForm(rs.getString("title"), rs.getString("full_name"), rs.getBoolean("can_submit"),
                    receipt, limits);
        }, student, token).stream().findFirst().orElseThrow(ApiException::notFound);
    }

    Receipt accept(String token, UUID student, HttpServletRequest request) throws IOException {
        var assignment = assignments.byToken(token);
        if (!uploads.tryAcquire()) {
            throw new ApiException(503, "SERVICE_UNAVAILABLE", "Повторите загрузку позже.");
        }
        try {
            return save(assignment, student, SubmissionArchive.read(request, limits));
        } finally {
            uploads.release();
        }
    }

    private Receipt save(Models.AssignmentRow assignment, UUID student, SubmissionArchive archive) {
        UUID id = UUID.randomUUID();
        String key = "submissions/" + id + "/archive.zip";
        var keys = new ArrayList<String>();
        keys.add(key);
        archive.files().forEach(file -> keys.add(file.key(id)));
        // Commit cleanup keys before writing objects so rollback leaves them queued
        jdbc.batchUpdate("insert into object_deletions(storage_key) values (?)",
                keys, keys.size(), (ps, value) -> ps.setString(1, value));
        return transactions.execute(status -> {
            var locked = jdbc.queryForList("""
                    select storage_key from object_deletions where storage_key = any(?) for update
                    """, String.class, (Object) keys.toArray(String[]::new));
            if (locked.size() != keys.size()) {
                throw new IllegalStateException("Cleanup lease lost");
            }
            assignments.lockTeacher(assignment.teacherId());
            assignments.owned(assignment.teacherId(), assignment.id());
            jdbc.update("""
                    insert into submission_slots(assignment_id, student_id) values (?, ?) on conflict do nothing
                    """, assignment.id(), student);
            if (!Boolean.TRUE.equals(jdbc.queryForObject("""
                    select can_submit from submission_slots where assignment_id = ? and student_id = ?
                    """, Boolean.class, assignment.id(), student))) {
                throw new ApiException(409, "SUBMISSION_ALREADY_ACCEPTED", "Работа уже принята.");
            }

            storage.put(key, archive.bytes(), "application/zip");
            for (var file : archive.files()) {
                storage.put(file.key(id), file.bytes(), "text/plain; charset=utf-8");
            }
            Receipt receipt = jdbc.queryForObject("""
                    with time as (select clock_timestamp() as accepted_at)
                    insert into submissions(id, assignment_id, student_id, archive_storage_key, archive_size_bytes,
                                            archive_sha256, empty_directories, submitted_at, expires_at)
                    select ?, ?, ?, ?, ?, ?, ?::jsonb, accepted_at, accepted_at + interval '3 years' from time
                    returning submitted_at
                    """, (rs, index) -> new Receipt(id, Inputs.instant(rs, "submitted_at"), archive.bytes().length),
                    id, assignment.id(), student, key, archive.bytes().length, SubmissionArchive.hash(archive.bytes()),
                    json.writeValueAsString(archive.emptyDirectories()));
            jdbc.batchUpdate("""
                    insert into submission_files(id, submission_id, relative_path, storage_key, size_bytes, sha256)
                    values (?, ?, ?, ?, ?, ?)
                    """, archive.files(), archive.files().size(), (ps, file) -> {
                ps.setObject(1, file.id());
                ps.setObject(2, id);
                ps.setString(3, file.path());
                ps.setString(4, file.key(id));
                ps.setInt(5, file.bytes().length);
                ps.setString(6, SubmissionArchive.hash(file.bytes()));
            });
            jdbc.update("""
                    update submission_slots set current_submission_id = ?, can_submit = false
                    where assignment_id = ? and student_id = ?
                    """, id, assignment.id(), student);
            queue.enqueueAi(id);
            queue.submissionChanged(assignment.id());
            jdbc.update("delete from object_deletions where storage_key = any(?)", (Object) keys.toArray(String[]::new));
            return receipt;
        });
    }

    byte[] source(UUID teacher, UUID id, UUID fileId) {
        String key = jdbc.query("""
                select f.storage_key from submission_files f join submissions s on s.id = f.submission_id
                join assignments a on a.id = s.assignment_id
                join submission_slots slot on slot.current_submission_id = s.id
                where s.id = ? and f.id = ? and a.teacher_id = ? and a.deleted_at is null
                """, (rs, index) -> rs.getString(1), id, fileId, teacher).stream().findFirst().orElseThrow(ApiException::notFound);
        return storage.get(key);
    }
}
