-- Company page lists roles with their openings (spec #82, step R5).
-- Runs in CI on Postgres 17 right after 20261224232000_company_roles_page.sql.
begin;

insert into public.skills (id, display_name) values
  (1, 'SQL'),
  (2, 'Java')
on conflict (id) do nothing;

insert into public.jobs (
  job_id, job_title, company_name, location_city, location_country,
  role_detail, first_seen, job_description, is_active, listing_confidence,
  last_verified_live_at
) values
  ('ax1', 'Branch:Teller_Pune',     'Axis Bank', 'Pune',      'India', null, 20261201, '',                           true,  'active', now() - interval '2 days'),
  ('ax2', 'Branch:Teller_Mumbai',   'Axis Bank', 'Mumbai',    'India', null, 20261202, repeat('real jd text ', 40),  true,  'active', now() - interval '1 day'),
  ('ax3', 'Branch:Teller_Delhi',    'Axis Bank', 'Delhi',     'India', null, 20261203, '',                           true,  'active', now()),
  ('ax4', 'Branch:Teller_Closed',   'Axis Bank', 'Chennai',   'India', null, 20261204, '',                           false, 'closed', now()),
  ('ax5', 'AI / ML Engineer',       'Axis Bank', 'Bengaluru', 'India', null, 20261205, repeat('ml jd ', 60),         true,  'active', now()),
  ('ax6', 'BI Engineer',            'Axis Bank', 'Bengaluru', 'India', null, 20261206, repeat('bi jd ', 60),         true,  'active', now()),
  ('ax7', 'Custom Software Eng',    'Axis Bank', 'Bengaluru', 'India', 'Java · 5',     20261207, '',                 true,  'active', now()),
  ('ax8', 'Custom Software Eng',    'Axis Bank', 'Bengaluru', 'India', 'SAP ABAP · 5', 20261208, '',                 true,  'active', now()),
  ('ot1', 'Branch:Teller_Pune',     'Other Co',  'Pune',      'India', null, 20261209, '',                           true,  'active', now());

insert into public.job_skills (job_id, skill_id, is_primary, required_level) values
  ('ax2', 1, true, 4),
  ('ax7', 2, true, 4);

refresh materialized view public.job_search_index;

-- Brand-new company added AFTER the hourly refresh: served via live fallback.
insert into public.jobs (
  job_id, job_title, company_name, location_city, location_country,
  role_detail, first_seen, job_description, is_active, listing_confidence,
  last_verified_live_at
) values
  ('nw1', 'Data Analyst', 'Fresh Co', 'Pune',      'India', null, 20261210, '',                          true, 'active', now()),
  ('nw2', 'Data Analyst', 'Fresh Co', 'Bengaluru', 'India', null, 20261211, repeat('fresh jd ', 50),     true, 'active', now());

create temp table page_axis as
  select * from public.company_roles_page('Axis Bank', 50, 0);

create temp table page_fresh as
  select * from public.company_roles_page('Fresh Co', 50, 0);

create temp table expected (what text, ok boolean);

insert into expected values
  ('axis returns one card per role (5 distinct live roles)',
    (select count(*) from page_axis) = 5),
  ('axis role_total is 5 and opening total_count is 7 (closed excluded)',
    (select bool_and(role_total = 5 and total_count = 7) from page_axis)),
  ('multi-city teller collapses to 3 openings and picks the copy with a JD (ax2)',
    (select job_id = 'ax2' and openings = 3 and primary_skills = array['SQL']
       from page_axis order by openings desc limit 1)),
  ('short-word titles stay separate roles (AI/ML vs BI)',
    (select count(*) from page_axis where job_id in ('ax5', 'ax6')) = 2),
  ('different role_detail skills stay separate roles (Java vs SAP)',
    (select count(*) from page_axis where job_id in ('ax7', 'ax8')) = 2),
  ('other companies never leak into axis page',
    not exists (select 1 from page_axis where job_id = 'ot1')),
  ('fallback serves a brand-new company not yet in job_search_index',
    (select count(*) = 1 and bool_and(job_id = 'nw2' and openings = 2 and role_total = 1 and total_count = 2)
       from page_fresh));

do $$
declare failed text;
begin
  select string_agg(what, E'\n  ') into failed from expected where ok is not true;
  if failed is not null then raise exception E'company roles, failed:\n  %', failed; end if;
  raise notice 'company roles: % cases passed', (select count(*) from expected);
end $$;

rollback;
