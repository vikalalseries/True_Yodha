-- AI reads one opening per role; the others take its answer. Spec #82, step R3.
--
-- The laptop's tagging model writes a 35-word role summary and a role domain, 28
-- seconds a job. On 2026-12-24 9,110 jobs waited, 71 hours of work, for about 2,900
-- roles. The prompt forbids places, dates and IDs, so one opening's answer is true
-- of the next.
--
-- An answer is shared when both openings are at one company, have one `job_role`,
-- and either
--   * the job states its skill and years (`role_detail`), which the role then
--     carries, or
--   * the two texts are identical. A bare title is not enough: Wipro's "Technical
--     Lead L1" is an Azure job in one posting and a testing job in the next.
--
-- It happens where a job is claimed, so the worker does not change: a job that
-- takes an answer is not claimed, and the worker files its message away. A shared
-- answer has no `enrichment_started_at`: no model started on it.
--
-- Vectors are not shared. Their input includes the place, and the laptop makes two
-- a second.
--
-- Both claim functions came from `scraper/sql/harden_forward_enrichment_priority.sql`
-- in myro-job-scraper; this is their definition now.
--
-- Reverse: re-create them from that file, then drop `private.take_role_answer` and
-- `idx_jobs_company_role`.

begin;

set local lock_timeout = '5s';

create index if not exists idx_jobs_company_role
    on public.jobs (company_name, public.job_role(job_title, location_city, role_detail))
 where is_active;

create or replace function private.take_role_answer(p_job_id text)
returns boolean
language plpgsql
set search_path = ''
as $$
declare
  v_job record;
  v_answer record;
begin
  select j.company_name, j.role_detail, j.job_description, j.enrichment_version,
         public.job_role(j.job_title, j.location_city, j.role_detail) as role
    into v_job
    from public.jobs as j
   where j.job_id = p_job_id
     and j.is_active
     and j.enrichment_status in ('pending', 'retryable', 'processing');
  if not found then
    return false;
  end if;

  select s.job_summary, s.role_domain, s.enrichment_model, s.enrichment_version
    into v_answer
    from public.jobs as s
   where s.is_active
     and s.company_name = v_job.company_name
     and public.job_role(s.job_title, s.location_city, s.role_detail) = v_job.role
     and s.job_id <> p_job_id
     and s.enrichment_status = 'complete'
     and s.enriched_source_hash = s.source_content_hash
     and s.enrichment_version = v_job.enrichment_version
     -- A model wrote it. A source that sent its own summary is not an answer.
     and s.enrichment_model is not null
     and (v_job.role_detail is not null or s.job_description = v_job.job_description)
   order by s.enriched_at desc nulls last
   limit 1;
  if not found then
    return false;
  end if;

  update public.jobs as j
     set job_summary = v_answer.job_summary,
         role_domain = v_answer.role_domain,
         enrichment_model = v_answer.enrichment_model,
         enrichment_version = v_answer.enrichment_version,
         enriched_source_hash = j.source_content_hash,
         enriched_at = now(),
         enrichment_started_at = null,
         enrichment_status = 'complete',
         enrichment_priority_requested_at = null,
         enrichment_last_error = null
   where j.job_id = p_job_id;
  return true;
end
$$;

create or replace function public.claim_job_enrichment(p_job_id text, p_source_content_hash text)
returns boolean
language plpgsql
set search_path = ''
as $$
begin
  perform 1
     from public.jobs as j
    where j.job_id = p_job_id
      and j.source_content_hash = p_source_content_hash
      and j.is_active is true
      and (
        j.enrichment_status in ('pending', 'retryable')
        or (j.enrichment_status = 'processing' and j.enrichment_started_at < now() - interval '30 minutes')
      )
      for update;
  if not found then
    return false;
  end if;
  if private.take_role_answer(p_job_id) then
    return false;
  end if;

  update public.jobs as j
     set enrichment_status = 'processing',
         enrichment_started_at = now(),
         enrichment_last_error = null
   where j.job_id = p_job_id;
  return true;
end
$$;

create or replace function public.read_priority_job_enrichment(p_qty integer default 10)
returns table(job_id text, source_content_hash text, enrichment_version text)
language plpgsql
set search_path = ''
as $$
declare
  v_ids text[];
begin
  select array_agg(c.job_id) into v_ids
    from (
      select j.job_id
        from public.jobs as j
       where j.is_active is true
         and j.source_content_hash is not null
         and j.enrichment_priority_requested_at is not null
         and (
           j.enrichment_status in ('pending', 'retryable')
           or (j.enrichment_status = 'processing' and j.enrichment_started_at < now() - interval '30 minutes')
         )
       order by j.enrichment_priority_requested_at, j.job_id
         for update skip locked
       limit greatest(1, least(p_qty, 100))
    ) as c;

  select array_agg(id) into v_ids from unnest(v_ids) as id where not private.take_role_answer(id);

  return query
    update public.jobs as j
       set enrichment_status = 'processing',
           enrichment_started_at = now(),
           enrichment_last_error = null
     where j.job_id = any (v_ids)
    returning j.job_id, j.source_content_hash, j.enrichment_version;
end
$$;

revoke all on function private.take_role_answer(text) from public;
grant execute on function private.take_role_answer(text) to service_role;

commit;

notify pgrst, 'reload schema';
