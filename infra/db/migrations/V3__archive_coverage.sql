alter table analysis_runs
    drop constraint structsim_run,
    add constraint structsim_run check (
        method = 'structsim'
        and contract_version in ('integritylens.core/2', 'integritylens.core/3')
        and revision >= 0
    );
