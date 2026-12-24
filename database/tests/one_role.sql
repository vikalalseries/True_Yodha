-- Which jobs are the same role (spec #82). Runs in CI after the migrations.
begin;

insert into public.jobs (job_id, job_title, company_name, location_city, location_country, role_detail, first_seen, job_description, last_verified_live_at) values
  ('ai',      'AI / ML Engineer',         'Acme', 'Bengaluru', 'India', null, 20261201, '', now()),
  ('bi',      'BI Engineer',              'Acme', 'Bengaluru', 'India', null, 20261202, '', now()),
  ('l1',      'Developer L1',             'Acme', 'Pune',      'India', null, 20261203, '', now()),
  ('l4',      'Developer L4',             'Acme', 'Pune',      'India', null, 20261204, '', now()),
  ('java',    'Custom Software Engineer', 'Acme', 'Pune',      'India', 'Java · 5', 20261205, '', now()),
  ('sap',     'Custom Software Engineer', 'Acme', 'Pune',      'India', 'SAP ABAP · 5', 20261206, '', now()),
  ('teller',  'Branch:Teller_Pune',       'Acme', 'Pune',      'India', null, 20261207, '', now() - interval '2 days'),
  ('teller2', 'Branch: Teller 48213',     'Acme', 'Pune',      'India', null, 20261208, '', now()),
  ('teller3', 'Branch:Teller_Mumbai',     'Acme', 'Mumbai',    'India', null, 20261209, '', now()),
  ('other',   'Branch:Teller_Pune',       'Beta', 'Pune',      'India', null, 20261210, '', now());

refresh materialized view public.job_search_index;

create temp table expected (what text, ok boolean);

insert into expected values
  ('short words count', public.job_role('AI / ML Engineer', '', null) = 'ai ml engineer'),
  ('a level is part of the role', public.job_role('Developer L3', 'Pune', null) = 'developer l3'),
  ('a job code is not', public.job_role('Developer R00352050', 'Pune', null) = 'developer'),
  ('its own city is not', public.job_role('Personal Banker_Navi Mumbai', 'Navi Mumbai', null) = 'personal banker'),
  ('C++ and C# stay apart', public.job_role('C++ Developer', '', null) <> public.job_role('C# Developer', '', null)),
  ('a title of only its city keeps a name', public.job_role('Pune', 'Pune', null) = 'pune'),
  ('a title in another script keeps a name', public.job_role('अभियंता', 'Pune', null) = 'अभियंता'),
  ('the stated skill is part of the role', public.job_role('Engineer', '', ' Java · 5 ') = 'engineer | java · 5'),
  ('the index and the row give one answer', not exists (
     select 1 from public.jobs j join public.job_search_index i using (job_id) where i.role_key is distinct from public.role_key(j)));

-- The scan: one job per company, role and place.
create temp table scanned as
  select job_id from public.title_scan(array['engineer', 'developer', 'teller']);
insert into expected values
  ('different roles are all read', (select count(*) from scanned where job_id in ('ai', 'bi', 'l1', 'l4', 'java', 'sap')) = 6),
  ('a repeat in one city is read once', (select array_agg(job_id) from scanned where job_id in ('teller', 'teller2')) = array['teller2']),
  ('another city and another company are their own', (select count(*) from scanned where job_id in ('teller3', 'other')) = 2),
  ('the copy a person was judged on stays', (
     select array_agg(job_id) from public.title_scan(p_positive => array['teller'], p_companies => array['Acme'], p_prefer => array['teller'])
      where job_id in ('teller', 'teller2')) = array['teller']);

-- Search: the same, newest copy first.
insert into expected values
  ('search shows a repeat once', (select array_agg(job_id order by job_id) from public.search_live_jobs(array['teller'])) = array['other', 'teller2', 'teller3']),
  ('search keeps different roles', (select count(*) from public.search_live_jobs(array['engineer'])) = 4),
  ('repeats do not use up the window', (select count(*) from public.search_live_jobs(array['teller'], p_limit => 3)) = 3);

do $$
declare failed text;
begin
  select string_agg(what, E'\n  ') into failed from expected where ok is not true;
  if failed is not null then raise exception E'one role, failed:\n  %', failed; end if;
  raise notice 'one role: % cases passed', (select count(*) from expected);
end $$;

rollback;
