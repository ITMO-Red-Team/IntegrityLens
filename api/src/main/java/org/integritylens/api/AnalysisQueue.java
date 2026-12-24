package org.integritylens.api;

import java.util.List;
import java.util.UUID;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

@Component
class AnalysisQueue {
    private static final String SNAPSHOT = """
            select current_submission_id as submission_id, 'target' as scope
            from submission_slots where assignment_id = ? and current_submission_id is not null
            union all
            select slot.current_submission_id, 'source'
            from assignment_sources src
            join submission_slots slot on slot.assignment_id = src.source_assignment_id
            where src.assignment_id = ? and slot.current_submission_id is not null
            """;

    private final JdbcTemplate jdbc;
    private final String structsimVersion;

    AnalysisQueue(JdbcTemplate jdbc, @Value("${integritylens.analysis.structsim-version}") String structsimVersion) {
        this.jdbc = jdbc;
        this.structsimVersion = structsimVersion;
    }

    List<UUID> outdatedSimilarityTeachers() {
        return jdbc.queryForList("""
                select distinct a.teacher_id from assignments a
                join analysis_runs r on r.assignment_id = a.id and r.revision = a.similarity_revision
                where a.deleted_at is null and r.method = 'structsim' and r.method_version <> ?
                """, UUID.class, structsimVersion);
    }

    // Caller holds the teacher lock: recheck after locking to avoid duplicate revisions.
    void refreshSimilarityVersion(UUID teacher) {
        jdbc.queryForList("""
                select a.id from assignments a
                join analysis_runs r on r.assignment_id = a.id and r.revision = a.similarity_revision
                where a.teacher_id = ? and a.deleted_at is null
                    and r.method = 'structsim' and r.method_version <> ?
                order by a.id
                """, UUID.class, teacher, structsimVersion).forEach(this::advance);
    }

    List<UUID> dependents(UUID source) {
        return jdbc.queryForList("""
                select assignment_id from assignment_sources where source_assignment_id = ? order by assignment_id
                """, UUID.class, source);
    }

    void submissionChanged(UUID assignment) {
        advance(assignment);
        dependents(assignment).forEach(this::advance);
    }

    void advance(UUID assignment) {
        var revisions = jdbc.query("""
                update assignments set similarity_revision = similarity_revision + 1
                where id = ? and deleted_at is null returning similarity_revision
                """, (rs, index) -> rs.getLong(1), assignment);
        if (revisions.isEmpty()) {
            return;
        }
        long revision = revisions.getFirst();
        cancelSimilarity(assignment);
        UUID run = UUID.randomUUID();
        int inserted = jdbc.update("""
                with inputs as (%s)
                insert into analysis_runs(id, method, contract_version, method_version, assignment_id, revision)
                select ?, 'structsim', 'integritylens.core/3', ?, ?, ?
                from inputs
                having count(*) >= 2 and count(*) filter (where scope = 'target') >= 1
                """.formatted(SNAPSHOT), assignment, assignment, run, structsimVersion, assignment, revision);
        if (inserted != 0) {
            jdbc.update("""
                    insert into analysis_run_inputs(run_id, submission_id, scope)
                    select ?, inputs.* from (%s) inputs
                    """.formatted(SNAPSHOT), run, assignment, assignment);
        }
    }

    void cancelSimilarity(UUID assignment) {
        jdbc.update("""
                update analysis_runs set status = 'cancelled', locked_by = null, heartbeat_at = null,
                    finished_at = now(), error_code = null
                where assignment_id = ? and method = 'structsim' and status in ('queued', 'running')
                """, assignment);
    }
}
