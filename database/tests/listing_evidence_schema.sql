-- The part of the production schema Listing Evidence touches, for a bare
-- Postgres 17 in CI. Column types, defaults and NOT NULLs are production's
-- (read 2026-12-23): the import crash of 2026-12-21 was a NOT NULL.
create role anon; create role authenticated; create role service_role;
create schema auth; create schema private;

create table auth.users (id uuid primary key default gen_random_uuid(), created_at timestamptz default now());
insert into auth.users (created_at) values (now() - interval '2 days'), (now() - interval '1 day');

create table public.job_source_runs (id uuid primary key default gen_random_uuid());

create table public.jobs (
  job_id text primary key,
  job_title text not null,
  job_description text not null,
  company_name text not null,
  industry text not null default 'unknown',
  apply_url text,
  role_domain text,
  batch_date integer,
  first_seen integer,
  last_seen integer,
  is_active boolean default true,
  ingestion_source varchar(30) not null default 'scraper',
  listing_venue text not null default 'career_page',
  listing_confidence text not null default 'uncertain'
    check (listing_confidence in ('active', 'uncertain', 'likely_closed', 'closed')),
  last_verified_live_at timestamptz,
  last_verification_attempt_at timestamptz,
  last_conclusive_verification_at timestamptz,
  consecutive_complete_misses integer not null default 0,
  consecutive_verify_failures smallint not null default 0,
  confidence_reason text,
  quarantined_at timestamptz,
  quarantine_until timestamptz,
  deletion_eligible_at timestamptz,
  retired_at timestamptz,
  reactivated_at timestamptz,
  lifecycle_updated_at timestamptz not null default now(),
  last_source_run_id uuid,
  ingested_at timestamptz not null default now()
);

create function public.listing_is_live(j public.jobs) returns boolean
language sql immutable parallel safe
as $$ select j.is_active is true and j.listing_confidence = 'active' $$;

create table public.job_listing_observations (
  id bigint generated always as identity primary key,
  job_id text not null,
  user_id uuid references auth.users (id) on delete set null,
  source_run_id uuid references public.job_source_runs (id) on delete set null,
  client_event_id uuid,
  observer text not null check (observer in ('scraper', 'verifier', 'user', 'operator')),
  result text not null,
  strength text not null check (strength in ('strong', 'medium', 'weak')),
  observed_at timestamptz not null default now(),
  evidence jsonb not null default '{}'::jsonb,
  verifier_version text,
  created_at timestamptz not null default now(),
  unique (user_id, client_event_id)
);

create table public.job_feedback_events (
  id bigint generated always as identity primary key,
  client_event_id uuid not null, job_id text not null, user_id uuid not null,
  feedback_kind text not null, reason_code text not null, surface text not null,
  created_at timestamptz not null default now()
);
create table public.job_applications (user_id uuid, job_id text, status text);
create table public.cv_versions (user_id uuid, job_id text);
create table public.job_apply_intents (user_id uuid, job_id text, listing_closed_at timestamptz);
create table public.user_dismissed_job_cards (user_id uuid, job_id text);
create table public.user_notifications (
  user_id uuid, kind text, source_id text, job_id text, title text, body text,
  action_url text, state text, match_count integer, read_at timestamptz, created_at timestamptz,
  unique (user_id, kind, source_id)
);

-- The triggers production already has. Their functions are replaced by
-- 20261223231000; these bodies only let the triggers exist first.
create function private.poof_closed_listing() returns trigger language plpgsql as $$ begin return new; end $$;
create function private.return_user_reported_listing() returns trigger language plpgsql as $$ begin return new; end $$;
create function private.capture_job_feedback_observation() returns trigger language plpgsql as $$ begin return new; end $$;

create trigger trg_poof_closed_listing after update of listing_confidence on public.jobs for each row
  when (new.listing_confidence = 'closed' and old.listing_confidence is distinct from 'closed'
        and old.listing_confidence is distinct from 'likely_closed')
  execute function private.poof_closed_listing();
create trigger trg_return_user_reported_listing after update of listing_confidence on public.jobs for each row
  when (new.listing_confidence = 'active' and old.listing_confidence is distinct from 'active'
        and old.confidence_reason = 'user_closed')
  execute function private.return_user_reported_listing();
create trigger trg_capture_job_feedback_observation after insert on public.job_feedback_events for each row
  execute function private.capture_job_feedback_observation();
