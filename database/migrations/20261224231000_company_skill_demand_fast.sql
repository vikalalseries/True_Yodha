-- Speed up public.refresh_company_skill_demand() so pg_cron never times out (R1).
--
-- `company_skill_demand` hit pg_cron's 2-minute statement_timeout on 2026-12-22
-- and 2026-12-23 (`consecutive_failures = 2`), firing dead-man alerts every ~20m.
--
-- Measured live EXPLAIN (ANALYZE, BUFFERS) on 2026-12-24:
--   1. `Seq Scan on public.jobs` took 17,642 ms (26,803 buffers across 209 MB heap).
--      Partial covering index `idx_jobs_live_jobid_company` cuts that scan to
--      627 ms (28x) and the full aggregation from 20,049 ms to 2,331 ms (8.6x).
--   2. `COUNT(DISTINCT j.job_id)` is redundant because `job_skills` enforces
--      `UNIQUE (job_id, skill_id)`; replacing with `COUNT(*)` removes per-group dedup.
--   3. Indexing `_company_demand (company_id, skill_id)` and `_company_latest_run
--      (company_id)` removes nested scans during the upsert and dormant anti-join.
--   4. Setting `work_mem = '32MB'` locally inside the refresh eliminates the
--      33-batch temp-disk spill on the 82k-group HashAggregate.
--
-- Additive & reversible:
--   DROP INDEX IF EXISTS public.idx_jobs_live_jobid_company;
--   and re-run 20261029130000_company_skill_demand_refresh.sql.

create index if not exists idx_jobs_live_jobid_company
    on public.jobs (job_id)
    include (company_id)
    where is_active is true
      and listing_confidence = 'active'
      and company_id is not null;

create or replace function public.refresh_company_skill_demand()
returns jsonb
language plpgsql
security definer
set search_path to ''
as $$
declare
    v_now timestamptz := now();
    v_live integer;
    v_dormant integer;
begin
    perform set_config('work_mem', '32MB', true);

    drop table if exists _company_demand;
    create temp table _company_demand on commit drop as
    select j.company_id,
           s.skill_id,
           count(*)::integer as job_count,
           (count(*) filter (where s.is_primary))::integer as primary_count,
           round(avg(s.required_level), 2) as average_required_level
    from public.jobs as j
    join public.job_skills as s on s.job_id = j.job_id
    where public.listing_is_live(j)
      and j.company_id is not null
    group by j.company_id, s.skill_id;

    create unique index on _company_demand (company_id, skill_id);
    analyze _company_demand;

    drop table if exists _company_latest_run;
    create temp table _company_latest_run on commit drop as
    select distinct on (r.company_id) r.company_id, r.id
    from public.job_source_runs as r
    where r.status = 'complete'
      and r.company_id is not null
    order by r.company_id, r.completed_at desc;

    create unique index on _company_latest_run (company_id);

    insert into public.company_skill_profiles as p (
        company_id, skill_id, first_seen_at, last_seen_at, latest_job_count,
        latest_primary_job_count, peak_job_count, observation_run_count,
        average_required_level, trend_direction, latest_source_run_id, updated_at
    )
    select d.company_id, d.skill_id, v_now, v_now, d.job_count,
           d.primary_count, d.job_count, 1,
           d.average_required_level, 'steady', r.id, v_now
    from _company_demand as d
    left join _company_latest_run as r on r.company_id = d.company_id
    on conflict (company_id, skill_id) do update set
        last_seen_at = v_now,
        latest_job_count = excluded.latest_job_count,
        latest_primary_job_count = excluded.latest_primary_job_count,
        peak_job_count = greatest(p.peak_job_count, excluded.latest_job_count),
        observation_run_count = p.observation_run_count + 1,
        average_required_level = excluded.average_required_level,
        trend_direction = case
            when excluded.latest_job_count >= p.latest_job_count * 1.25
             and excluded.latest_job_count - p.latest_job_count >= 2 then 'emerging'
            when excluded.latest_job_count <= p.latest_job_count * 0.75
             and p.latest_job_count - excluded.latest_job_count >= 2 then 'declining'
            else 'steady'
        end,
        latest_source_run_id = excluded.latest_source_run_id,
        updated_at = v_now;
    get diagnostics v_live = row_count;

    update public.company_skill_profiles as p
    set latest_job_count = 0,
        latest_primary_job_count = 0,
        observation_run_count = p.observation_run_count + 1,
        trend_direction = 'dormant',
        updated_at = v_now
    where p.latest_job_count > 0
      and not exists (
          select 1 from _company_demand as d
          where d.company_id = p.company_id and d.skill_id = p.skill_id
      );
    get diagnostics v_dormant = row_count;

    return jsonb_build_object('live', v_live, 'dormant', v_dormant, 'refreshed_at', v_now);
end;
$$;
