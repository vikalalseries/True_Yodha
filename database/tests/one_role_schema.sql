-- The part of the production schema the role label touches, for a bare Postgres
-- 17 in CI. `title_scan` and `search_live_jobs` then come from their migrations.
create role anon; create role authenticated; create role service_role;
create extension if not exists pg_trgm with schema public;

create table public.jobs (
  job_id text primary key,
  job_title text not null,
  job_description text not null default '',
  company_name text not null,
  location_city text,
  location_country varchar,
  location_mode varchar,
  locations text[],
  role_domain text,
  role_family text,
  seniority_level text,
  min_years_experience integer,
  max_years_experience integer,
  first_seen integer,
  is_active boolean default true,
  listing_confidence text not null default 'active',
  last_verified_live_at timestamptz default now()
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
