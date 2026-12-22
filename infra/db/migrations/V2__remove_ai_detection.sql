drop table ai_results;
delete from analysis_runs where method = 'ai';

alter table analysis_runs
    drop column submission_id,
    alter column assignment_id set not null,
    alter column revision set not null,
    add constraint structsim_run check (
        method = 'structsim' and contract_version = 'integritylens.core/2' and revision >= 0
    );
