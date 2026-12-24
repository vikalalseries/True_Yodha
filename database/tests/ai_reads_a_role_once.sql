-- A changed text is read again, and AI reads one opening per role (spec #82 R3).
begin;

create temp table expected (what text, ok boolean);

-- ── A changed text ───────────────────────────────────────────────────────────

insert into public.jobs (job_id, job_title, company_name, job_description, source_content_hash, enrichment_status, enrichment_version)
values ('text', 'Engineer', 'Acme', 'old', 'h1', 'complete', 'v1'), ('same', 'Engineer', 'Acme', 'old', 'h1', 'complete', 'v1'),
       ('legacy', 'Engineer', 'Acme', 'old', null, null, null);
insert into public.skill_floor_queue (job_id, claimed_at, claimed_by, attempted_at, floored)
select job_id, now() - interval '2 days', 'drain', now() - interval '2 days', true from public.jobs where job_id in ('text', 'same', 'legacy');
insert into public.job_skills values ('text', 1), ('same', 1), ('legacy', 1);
delete from pgmq.sent;

update public.jobs set job_description = 'new', source_content_hash = 'h2' where job_id in ('text', 'legacy');
update public.jobs set source_content_hash = 'h1' where job_id = 'same';

insert into expected values
  ('its old skills go', not exists (select 1 from public.job_skills where job_id = 'text')),
  ('and the skill reader gets it back', exists (select 1 from public.skill_floor_queue
     where job_id = 'text' and attempted_at is null and claimed_at is null and claimed_by is null and floored is false)),
  ('and the tagging model does', (select count(*) from pgmq.sent where message ->> 'job_id' = 'text') = 1),
  ('an unchanged text keeps its skills and its place', exists (select 1 from public.job_skills where job_id = 'same')
     and exists (select 1 from public.skill_floor_queue where job_id = 'same' and attempted_at is not null)),
  ('a job from before the queue is left alone', exists (select 1 from public.job_skills where job_id = 'legacy'));

-- ── One answer per role ──────────────────────────────────────────────────────

create function pg_temp.job(p_id text, p_title text, p_city text, p_detail text, p_text text, p_status text,
                            p_company text default 'Accenture', p_model text default 'gemma') returns void
language sql as $$
  insert into public.jobs (job_id, job_title, company_name, location_city, role_detail, job_description, source_content_hash,
                           enrichment_status, enrichment_version, job_summary, role_domain, enriched_source_hash, enrichment_model, enriched_at)
  select p_id, p_title, p_company, p_city, p_detail, p_text, 'hash-' || p_id, p_status, 'v1',
         case when p_status = 'complete' then 'Builds ' || p_id end, case when p_status = 'complete' then 'Software Engineering' end,
         case when p_status = 'complete' then 'hash-' || p_id end, case when p_status = 'complete' then p_model end,
         case when p_status = 'complete' then now() end
$$;

select pg_temp.job('java-read', 'Custom Software Engineer', 'Pune', 'Java · 5', 'one wording', 'complete');
select pg_temp.job('java-new', 'Custom Software Engineer', 'Mumbai', 'Java · 5', 'another wording', 'pending');
select pg_temp.job('java-senior', 'Custom Software Engineer', 'Mumbai', 'Java · 7.5', 'another wording', 'pending');
select pg_temp.job('java-elsewhere', 'Custom Software Engineer', 'Pune', 'Java · 5', 'one wording', 'pending', 'Beta');
select pg_temp.job('lead-read', 'Technical Lead L1', 'Pune', null, 'Azure integrations', 'complete', 'Wipro');
select pg_temp.job('lead-same', 'Technical Lead L1', 'Kochi', null, 'Azure integrations', 'pending', 'Wipro');
select pg_temp.job('lead-other', 'Technical Lead L1', 'Kochi', null, 'Test automation', 'pending', 'Wipro');
select pg_temp.job('src-read', 'Teller', 'Pune', null, 'Cash desk', 'complete', 'Axis', null);
select pg_temp.job('src-new', 'Teller', 'Kochi', null, 'Cash desk', 'pending', 'Axis');

create temp table claimed as
  select id, public.claim_job_enrichment(id, 'hash-' || id) as by_model
    from unnest(array['java-new', 'java-senior', 'java-elsewhere', 'lead-same', 'lead-other', 'src-new']) as id;

insert into expected values
  ('the same role takes its answer', exists (select 1 from public.jobs where job_id = 'java-new' and enrichment_status = 'complete'
     and job_summary = 'Builds java-read' and role_domain = 'Software Engineering' and enriched_source_hash = 'hash-java-new')),
  ('and no model starts on it', (select not by_model from claimed where id = 'java-new')
     and (select enrichment_started_at is null from public.jobs where job_id = 'java-new')),
  ('more years is another role', (select by_model from claimed where id = 'java-senior')),
  ('another company is another role', (select by_model from claimed where id = 'java-elsewhere')),
  ('one text needs no stated skill', exists (select 1 from public.jobs where job_id = 'lead-same' and job_summary = 'Builds lead-read')),
  ('one title with another text is read', (select by_model from claimed where id = 'lead-other')),
  ('a summary no model wrote is not an answer', (select by_model from claimed where id = 'src-new')),
  ('a job being read is not claimed twice', not public.claim_job_enrichment('java-senior', 'hash-java-senior')),
  ('an old message claims nothing', not public.claim_job_enrichment('lead-other', 'hash-from-before'));

-- A read a person asked for comes first, and takes a known answer too.
select pg_temp.job('java-asked', 'Custom Software Engineer', 'Delhi', 'Java · 5', 'third wording', 'pending');
select pg_temp.job('sap-asked', 'Custom Software Engineer', 'Delhi', 'SAP · 5', 'sap wording', 'pending');
update public.jobs set enrichment_priority_requested_at = now() where job_id in ('java-asked', 'sap-asked');
create temp table asked as select job_id from public.read_priority_job_enrichment(10);
insert into expected values
  ('only the unknown role goes to the model', (select array_agg(job_id) from asked) = array['sap-asked']),
  ('the known one is answered', exists (select 1 from public.jobs where job_id = 'java-asked' and enrichment_status = 'complete')),
  ('nothing asked for returns nothing', (select count(*) from public.read_priority_job_enrichment(10)) = 0);

do $$
declare failed text;
begin
  select string_agg(what, E'\n  ') into failed from expected where ok is not true;
  if failed is not null then raise exception E'AI reads a role once, failed:\n  %', failed; end if;
  raise notice 'AI reads a role once: % cases passed', (select count(*) from expected);
end $$;

rollback;
