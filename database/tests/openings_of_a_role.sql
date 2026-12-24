-- One card per role in any city (spec #82 R2). Runs in CI after the migrations.
begin;

insert into public.jobs (job_id, job_title, company_name, location_city, location_country, role_family, first_seen, job_description, is_active, last_verified_live_at) values
  ('pune',    'Branch:Teller_Pune',   'Acme', 'Pune',   'India', 'Banking', 20261201, '', true, now()),
  ('pune2',   'Branch: Teller 48213', 'Acme', 'Pune',   'India', 'Banking', 20261202, repeat('x', 400), true, now() - interval '3 days'),
  ('mumbai',  'Branch:Teller_Mumbai', 'Acme', 'Mumbai', 'India', 'Banking', 20261203, '', true, now()),
  ('mumbai2', 'Branch: Teller',       'Acme', 'Mumbai', 'India', 'Banking', 20261204, repeat('x', 400), true, now()),
  ('closed',  'Branch:Teller_Delhi',  'Acme', 'Delhi',  'India', 'Banking', 20261205, '', false, now()),
  ('other',   'Branch:Teller_Pune',   'Beta', 'Pune',   'India', 'Banking', 20261206, '', true, now()),
  ('lead',    'Branch Lead',          'Acme', 'Pune',   'India', 'Banking', 20261207, '', true, now());
insert into public.user_profiles values (auth.uid(), null, null, array['Banking'], null, null);

refresh materialized view public.job_search_index;

create temp table expected (what text, ok boolean);

insert into expected values
  ('a card counts the open ones in every city', (select public.openings(j) from public.jobs j where job_id = 'pune') = 4),
  ('a role with one opening says one', (select public.openings(j) from public.jobs j where job_id = 'lead') = 1),
  ('the scan names the role', (
     select count(distinct role_key) = 1 from public.title_scan(array['teller']) where company_name = 'Acme')),
  ('the whole scan is one value, with every field', (
     select json_array_length(rows) = (select count(*) from public.title_scan(array['teller']))
            and (rows -> 0) ->> 'role_key' = 'branch teller' and (rows -> 0) ->> 'title_score' is not null
       from public.title_scan_rows(array['teller']) rows)),
  ('a scan that finds nothing is an empty list', public.title_scan_rows(array['astronaut'])::text = '[]');

insert into expected
  select 'each open city once, with its count',
         jsonb_object_agg(location_city, openings) = '{"Pune": 2, "Mumbai": 2}'
    from public.role_openings('pune', auth.uid());
insert into expected values
  ('they stay on the opening they are on', exists (select 1 from public.role_openings('pune', auth.uid()) where job_id = 'pune')),
  ('else the one with a description', exists (select 1 from public.role_openings('pune', auth.uid()) where job_id = 'mumbai2'));
insert into public.user_job_matches values (auth.uid(), 'mumbai');
insert into expected values
  ('but the one judged for them comes first', exists (select 1 from public.role_openings('pune', auth.uid()) where job_id = 'mumbai')),
  ('a closed job still finds the open ones', (select count(*) from public.role_openings('closed', auth.uid())) = 2),
  ('the places add up to the card''s count', (select sum(openings) from public.role_openings('pune', auth.uid())) = 4);

-- A pass.
insert into expected values
  ('before a pass the role is offered', exists (select 1 from public.candidates_for_user(auth.uid()) where job_id in ('pune', 'pune2', 'mumbai', 'mumbai2')));
select public.pass_on_role('pune');
select public.pass_on_role('gone');
insert into expected values
  ('a pass keeps the role', (select company_name || '/' || role_key from public.user_dismissed_job_cards where job_id = 'pune') = 'Acme/branch teller'),
  ('a pass on a deleted job is still a pass', (select role_key is null from public.user_dismissed_job_cards where job_id = 'gone')),
  ('the role is not offered in another city', not exists (select 1 from public.candidates_for_user(auth.uid()) where job_id in ('pune', 'pune2', 'mumbai', 'mumbai2'))),
  ('the same title elsewhere still is', exists (select 1 from public.candidates_for_user(auth.uid()) where job_id = 'other'));
delete from public.jobs where job_id = 'pune';
select public.pass_on_role('pune');
insert into expected values
  ('passing again does not forget the role', (select role_key from public.user_dismissed_job_cards where job_id = 'pune') = 'branch teller');

do $$
declare failed text;
begin
  select string_agg(what, E'\n  ') into failed from expected where ok is not true;
  if failed is not null then raise exception E'openings of a role, failed:\n  %', failed; end if;
  raise notice 'openings of a role: % cases passed', (select count(*) from expected);
end $$;

rollback;
