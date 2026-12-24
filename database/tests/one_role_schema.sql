-- The part of the production schema the role label touches, for a bare Postgres
-- 17 in CI. `title_scan` and `search_live_jobs` then come from their migrations.
create role anon; create role authenticated; create role service_role;
create extension if not exists pg_trgm with schema public;

create table public.jobs (
  job_id text primary key,
  job_title text not null,
  job_description text not null default '',
  company_name text not null,
  location text,
  location_raw text,
  location_city text,
  location_country varchar,
  location_mode varchar,
  location_quality varchar,
  locations text[],
  location_states text[],
  career_band text,
  apply_url text default 'https://example.com',
  last_conclusive_verification_at timestamptz default now(),
  ingested_at timestamptz default now(),
  role_domain text,
  role_family text,
  seniority_level text,
  min_years_experience integer,
  max_years_experience integer,
  first_seen integer,
  is_active boolean default true,
  listing_confidence text not null default 'active',
  last_verified_live_at timestamptz default now(),
  main_skills text[],
  job_summary text,
  source_content_hash text,
  enriched_source_hash text,
  job_content_hash text,
  enrichment_status text,
  enrichment_model text,
  enrichment_version text,
  enrichment_queued_at timestamptz,
  enrichment_started_at timestamptz,
  enriched_at timestamptz,
  enrichment_last_error text,
  enrichment_priority_requested_at timestamptz
);

create function public.listing_is_live(j public.jobs) returns boolean
language sql immutable parallel safe
as $$ select j.is_active is true and j.listing_confidence = 'active' $$;

create function public.title_words(p_text text) returns text[]
language sql immutable parallel safe set search_path = ''
as $$
  select coalesce(array_agg(distinct case when length(w) > 7 then left(w, 6) else w end), array[]::text[])
    from regexp_split_to_table(lower(coalesce(p_text, '')), '[^a-z+#]+') as w
   where length(w) >= 3
     and w <> all (array['and', 'the', 'for', 'with', 'from', 'into', 'other', 'all'])
$$;

-- 20261213110000 replaces it.
create materialized view public.job_search_index as select job_id from public.jobs;

-- The tagging queue. pgmq is not in the CI image, so its one call is recorded.
create schema private; create schema pgmq;
create table pgmq.sent (message jsonb);
create function pgmq.send(p_queue text, p_message jsonb, p_delay integer) returns bigint
language sql as $$ insert into pgmq.sent values (p_message); select 1::bigint $$;

create table public.skills (
  id integer primary key,
  display_name text not null,
  skill_kind text
);
create table public.job_skills (
  job_id text not null,
  skill_id integer not null,
  is_primary boolean not null default false,
  required_level integer
);
create table public.skill_floor_queue (
  job_id text primary key references public.jobs (job_id) on delete cascade,
  enqueued_at timestamptz not null default now(),
  claimed_at timestamptz,
  claimed_by text,
  attempted_at timestamptz,
  floored boolean not null default false
);

-- 20261224190000 replaces it. The state trigger is production's, for a text change.
create function private.queue_job_enrichment_change() returns trigger
language plpgsql as $$ begin return new; end $$;
create trigger queue_job_enrichment_change after insert or update of source_content_hash on public.jobs
  for each row execute function private.queue_job_enrichment_change();
create function private.prepare_job_enrichment_state() returns trigger
language plpgsql as $$
begin
  if new.source_content_hash is distinct from old.source_content_hash then
    new.job_summary := null; new.role_domain := null; new.enriched_source_hash := null;
    new.enrichment_status := 'pending'; new.enrichment_queued_at := now();
  end if;
  return new;
end $$;
create trigger prepare_job_enrichment_state before update of source_content_hash on public.jobs
  for each row execute function private.prepare_job_enrichment_state();

-- The person: who they are, what they passed on, what was judged for them.
create schema auth;
create function auth.uid() returns uuid language sql stable
as $$ select '00000000-0000-0000-0000-000000000001'::uuid $$;
create table public.user_profiles (
  id uuid primary key, years_experience numeric, target_seniority text,
  target_role_titles text[], explored_career_bands text[], target_location_countries text[]);
create table public.user_skills (user_id uuid, skill_id integer);
create table public.job_applications (user_id uuid, job_id text);
create table public.user_job_matches (user_id uuid, job_id text);
create table public.user_dismissed_job_cards (
  user_id uuid not null, job_id text not null, dismissed_at timestamptz not null default now(),
  primary key (user_id, job_id));
