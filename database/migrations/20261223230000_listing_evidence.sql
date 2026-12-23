-- One place decides whether a listing is live. Spec #81
-- (specs/ARCHITECTURE_LISTING_EVIDENCE.md). This file only adds: nothing calls
-- these functions until 20261223231000.
--
-- Four writers in two repos each spelled the lifecycle columns, and two more
-- wrote half of them. On 2026-12-21 one of the halves broke: a four-column
-- sighting was sent to `ingest_job_observations`, which tried to INSERT it, and
-- 16 of 251 companies failed to import. About 1,060 new jobs stayed hidden and
-- the 30-day close was skipped for every company.
--
-- A caller now says what it saw. `record_listing_evidence` decides.
--
-- Decisions (Shivam, 2026-12-23): a job nobody confirmed for 30 days is hidden,
-- not closed, and removed after 60; and the user is correct, so a dead-link
-- report closes the job and no check of ours reopens it.
--
-- Reverse: drop the four functions and `listing_upkeep`.

begin;

set local lock_timeout = '5s';

alter table public.job_listing_observations
  drop constraint if exists job_listing_observations_result_check;
alter table public.job_listing_observations
  add constraint job_listing_observations_result_check check (result = any (array[
    'seen_live', 'apply_live', 'source_missing', 'closed', 'redirected', 'wrong_role',
    'blocked', 'timeout', 'error', 'unroutable', 'source_failure', 'unconfirmed'
  ]::text[])) not valid;

-- When each upkeep step last ran and what it did. Read by /health and the
-- Notice closer: a step that stopped cannot report itself.
create table if not exists public.listing_upkeep (
  step   text primary key check (step in ('hide_unconfirmed', 'check_round')),
  ran_at timestamptz not null default now(),
  result jsonb not null default '{}'::jsonb
);
alter table public.listing_upkeep enable row level security;
revoke all on public.listing_upkeep from anon, authenticated;
grant select, insert, update on public.listing_upkeep to service_role;

create or replace function public.record_listing_evidence(
  p_kind          text,
  p_job_ids       text[],
  p_observed_at   timestamptz default now(),
  p_reason        text default null,
  p_detail        jsonb default '{}'::jsonb,
  p_source_run_id uuid default null
)
returns jsonb
language plpgsql
set search_path = ''
as $$
declare
  -- Nothing is observed in the future: a caller's clock may run ahead of ours.
  v_at       timestamptz := least(coalesce(p_observed_at, now()), now());
  v_detail   jsonb := coalesce(p_detail, '{}'::jsonb);
  v_observer text;
  v_state    text;
  v_result   text;
  v_reason   text;
  v_strength text;
  v_check    boolean := p_kind in ('checked_open', 'checked_closed', 'check_doubtful');
  v_user     boolean := p_kind in ('reported_open', 'reported_closed', 'reported_doubtful');
  v_moved    integer := 0;
  v_kept     integer := 0;
begin
  select k.observer, k.state, k.result, k.reason, k.strength
    into v_observer, v_state, v_result, v_reason, v_strength
    from (values
      ('listed',            'scraper',  'active',    'seen_live',      'complete_source_seen',   'medium'),
      ('missing',           'scraper',  'closed',    'source_missing', 'complete_source_miss_1', 'medium'),
      ('checked_open',      'verifier', 'active',    'seen_live',      'verifier_live',          'strong'),
      ('checked_closed',    'verifier', 'closed',    'closed',         'verifier_closed',        'strong'),
      ('check_doubtful',    'verifier', 'uncertain', 'redirected',     'verifier_doubtful',      'medium'),
      ('check_unanswered',  'verifier', null,        'blocked',        'verifier_unreachable',   'weak'),
      ('reported_open',     'user',     'active',    'apply_live',     'user_confirmed_live',    'strong'),
      ('reported_closed',   'user',     'closed',    'closed',         'user_closed',            'strong'),
      ('reported_doubtful', 'user',     'uncertain', 'error',          'user_doubtful',          'medium'),
      ('unconfirmed',       'operator', null,        'unconfirmed',    null,                     'weak')
    ) as k(kind, observer, state, result, reason, strength)
   where k.kind = p_kind;
  if v_observer is null then
    raise exception 'record_listing_evidence: unknown kind %', p_kind;
  end if;
  v_result   := coalesce(v_detail ->> 'result', v_result);
  v_strength := coalesce(v_detail ->> 'strength', v_strength);
  v_reason   := coalesce(p_reason, v_reason);

  -- The lock in 20261223232000 lets only this function change a live state.
  perform set_config('myro.listing_evidence', 'on', true);

  -- What a person told us is kept whether or not it changes anything.
  if v_user then
    insert into public.job_listing_observations
      (job_id, user_id, client_event_id, observer, result, strength, observed_at, evidence, verifier_version)
    select j.job_id, (v_detail ->> 'user_id')::uuid, (v_detail ->> 'client_event_id')::uuid,
           v_observer, v_result, v_strength, v_at,
           v_detail - array['user_id', 'client_event_id', 'result', 'strength', 'version'],
           v_detail ->> 'version'
      from public.jobs as j
     where j.job_id = any (p_job_ids)
    on conflict (user_id, client_event_id) do nothing;
  end if;

  if p_kind = 'check_unanswered' then
    update public.jobs as j
       set consecutive_verify_failures = least(j.consecutive_verify_failures + 1, 100),
           last_verification_attempt_at = v_at
     where j.job_id = any (p_job_ids);
  end if;

  with seen as materialized (
    select j.job_id,
           j.listing_confidence as was,
           j.is_active is true as was_up,
           j.confidence_reason is null as first_word,
           case
             when p_kind = 'unconfirmed' then
               case
                 when j.ingestion_source <> 'scraper' then null
                 -- Always hidden first. Only a job already hidden is removed.
                 when j.listing_confidence = 'uncertain'
                  and coalesce(j.last_verified_live_at, j.ingested_at) < v_at - interval '60 days' then 'closed'
                 when public.listing_is_live(j)
                  and j.last_verified_live_at < v_at - interval '30 days' then 'uncertain'
               end
             when p_kind = 'check_unanswered' then
               -- One refused read says nothing about the job. Two in a row leave us
               -- with no current basis for the claim.
               case when j.consecutive_verify_failures >= 2 then 'uncertain' end
             else v_state
           end as next,
           -- Newer evidence wins. A list and a check in the same instant: the check.
           -- A job nothing has spoken for yet takes the first word it gets.
           (j.confidence_reason is null
             or case when p_kind in ('listed', 'missing')
                     then j.lifecycle_updated_at < v_at
                     else j.lifecycle_updated_at <= v_at end) as newer,
           j.confidence_reason as was_reason,
           j.last_verified_live_at as was_confirmed
      from public.jobs as j
     where j.job_id = any (p_job_ids)
     order by j.job_id
       for update
  ),
  accepted as materialized (
    select s.*, (s.was_up and s.was = 'active') as was_live
      from seen as s
     where s.next is not null
       and s.newer
       -- The user is correct: only the company's own list outranks a report.
       and not (p_kind = 'checked_open' and s.was = 'closed' and s.was_reason = 'user_closed')
       -- Doubt never half-opens a closed job, and never says the same thing twice.
       and not (s.next = 'uncertain' and (s.was in ('closed', 'likely_closed', 'uncertain') or not s.was_up))
       -- Already closed: the clock to its removal does not move.
       and not (s.next = 'closed' and s.was = 'closed' and not s.was_up)
       -- A second sighting on one day changes nothing.
       and not (p_kind = 'listed' and s.was_up and s.was = 'active'
                and s.was_confirmed >= date_trunc('day', v_at))
  ),
  changed as (
    update public.jobs as j
       set is_active = (a.next <> 'closed'),
           listing_confidence = a.next,
           confidence_reason = coalesce(
             v_reason,
             case a.next when 'closed' then 'unconfirmed_60_days' else 'unconfirmed_30_days' end),
           last_verified_live_at =
             case when a.next = 'active' then greatest(j.last_verified_live_at, v_at) else j.last_verified_live_at end,
           last_conclusive_verification_at =
             case when v_check or p_kind in ('reported_open', 'reported_closed')
                  then v_at else j.last_conclusive_verification_at end,
           last_verification_attempt_at =
             case when p_kind = 'unconfirmed' then j.last_verification_attempt_at else v_at end,
           consecutive_verify_failures =
             case when v_check or a.next = 'active' then 0 else j.consecutive_verify_failures end,
           consecutive_complete_misses =
             case when a.next = 'active' then 0
                  when p_kind = 'missing' then 1
                  else j.consecutive_complete_misses end,
           -- `listing_time._found_live` reads a check as open when this and the
           -- conclusive clock hold one instant. A list never writes both.
           reactivated_at =
             case when p_kind in ('checked_open', 'reported_open') then v_at
                  when a.next = 'active' and not a.was_live and not a.first_word then v_at
                  else j.reactivated_at end,
           quarantined_at       = case a.next when 'closed' then now() when 'active' then null else j.quarantined_at end,
           quarantine_until     = case a.next when 'closed' then now() + interval '1 hour' when 'active' then null else j.quarantine_until end,
           deletion_eligible_at = case a.next when 'closed' then now() + interval '1 hour' when 'active' then null else j.deletion_eligible_at end,
           retired_at           = case a.next when 'closed' then now() when 'active' then null else j.retired_at end,
           last_source_run_id   = coalesce(p_source_run_id, j.last_source_run_id),
           lifecycle_updated_at = v_at
      from accepted as a
     where j.job_id = a.job_id
    returning j.job_id, a.was, a.was_up, a.next, a.first_word,
              (a.was is distinct from a.next or a.was_up is distinct from (a.next <> 'closed')) as did_move
  ),
  told as (
    insert into public.job_listing_observations
      (job_id, source_run_id, observer, result, strength, observed_at, evidence, verifier_version)
    select c.job_id, p_source_run_id, v_observer, v_result, v_strength, v_at,
           (v_detail - array['result', 'strength', 'version'])
             || jsonb_build_object('from', c.was, 'to', c.next),
           v_detail ->> 'version'
      from changed as c
     where c.did_move and not v_user
       -- A new job's first sighting is not history. There are thousands a week.
       and not (c.first_word and c.next = 'active')
    returning 1
  )
  select count(*) filter (where c.did_move), count(*) filter (where not c.did_move)
    into v_moved, v_kept
    from changed as c;

  perform set_config('myro.listing_evidence', '', true);

  return jsonb_build_object(
    'moved', v_moved,
    'confirmed', v_kept,
    'skipped', cardinality(coalesce(p_job_ids, '{}'::text[])) - v_moved - v_kept
  );
end;
$$;

revoke all on function public.record_listing_evidence(text, text[], timestamptz, text, jsonb, uuid) from public, anon, authenticated;
grant execute on function public.record_listing_evidence(text, text[], timestamptz, text, jsonb, uuid) to service_role;

comment on function public.record_listing_evidence(text, text[], timestamptz, text, jsonb, uuid) is
  'Listing Evidence: the one writer of a listing''s live state. CONTEXT.md, spec #81.';

-- ── 30 and 60 days ──────────────────────────────────────────────────────────

-- Daily, in the database, so no scrape that failed can skip it. It refuses a
-- night that would hide a tenth of what is live: that is a broken belt, not a
-- tenth of the market closing, and the Notice reads the refusal.
create or replace function public.hide_unconfirmed_listings(p_max_share numeric default 0.10)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_live   integer;
  v_due    text[];
  v_hiding integer;
  v_result jsonb;
begin
  select count(*) into v_live from public.jobs as j where public.listing_is_live(j);

  select array_agg(d.job_id), count(*) filter (where d.live)
    into v_due, v_hiding
    from (
      select j.job_id, true as live
        from public.jobs as j
       where public.listing_is_live(j)
         and j.last_verified_live_at < now() - interval '30 days'
         and j.ingestion_source = 'scraper'
      union all
      select j.job_id, false
        from public.jobs as j
       where j.listing_confidence = 'uncertain' and j.is_active is true
         and coalesce(j.last_verified_live_at, j.ingested_at) < now() - interval '60 days'
         and j.ingestion_source = 'scraper'
    ) as d;

  if v_hiding > v_live * p_max_share then
    v_result := jsonb_build_object('refused', true, 'would_hide', v_hiding, 'live', v_live);
  elsif v_due is null then
    v_result := jsonb_build_object('refused', false, 'moved', 0, 'live', v_live);
  else
    v_result := public.record_listing_evidence('unconfirmed', v_due)
      || jsonb_build_object('refused', false, 'live', v_live);
  end if;

  insert into public.listing_upkeep as u (step, ran_at, result)
  values ('hide_unconfirmed', now(), v_result)
  on conflict (step) do update set ran_at = excluded.ran_at, result = excluded.result;
  return v_result;
end;
$$;

revoke all on function public.hide_unconfirmed_listings(numeric) from public, anon, authenticated;
grant execute on function public.hide_unconfirmed_listings(numeric) to service_role;

-- ── Which listings to ask about next ────────────────────────────────────────

-- The oldest unconfirmed first, and before them the ones nothing has ever
-- confirmed: a new job is hidden until something does. A list cut short
-- (Workday shows 2,000 of Accenture's 32,597) can never confirm the rest.
-- Claimed as it is read, so a board that never answers waits a day and does not
-- hold the queue.
create or replace function public.claim_listings_to_check(
  p_limit integer default 120,
  p_older_than interval default interval '10 days'
)
returns table (job_id text, job_title text, apply_url text, listing_confidence text)
language sql
set search_path = ''
as $$
  -- Each arm walks idx_jobs_listing_confidence from its old end and stops at the
  -- limit, so the hourly claim never reads the whole backlog.
  with shown as (
    select j.job_id, j.last_verified_live_at as confirmed
      from public.jobs as j
     where public.listing_is_live(j)
       and j.last_verified_live_at < now() - p_older_than
       and j.ingestion_source = 'scraper' and j.apply_url like 'http%'
       and (j.last_verification_attempt_at is null
            or j.last_verification_attempt_at < now() - interval '1 day')
     order by j.last_verified_live_at asc
     limit greatest(1, least(p_limit, 500))
  ),
  hidden as (
    select j.job_id, j.last_verified_live_at as confirmed
      from public.jobs as j
     where j.listing_confidence = 'uncertain' and j.is_active is true
       and (j.last_verified_live_at is null or j.last_verified_live_at < now() - p_older_than)
       and j.ingestion_source = 'scraper' and j.apply_url like 'http%'
       and (j.last_verification_attempt_at is null
            or j.last_verification_attempt_at < now() - interval '1 day')
     order by j.last_verified_live_at desc
     limit greatest(1, least(p_limit, 500))
  ),
  due as (
    select q.job_id
      from (
        -- About to be hidden, then never confirmed, then simply old.
        select s.job_id, case when s.confirmed < now() - interval '25 days' then 0 else 2 end as turn, s.confirmed
          from shown as s
        union all
        select h.job_id, 1, h.confirmed from hidden as h
      ) as q
     order by q.turn, q.confirmed asc nulls first, q.job_id
     limit greatest(1, least(p_limit, 500))
  )
  update public.jobs as j
     set last_verification_attempt_at = now()
    from due
   where j.job_id = due.job_id
  returning j.job_id, j.job_title, j.apply_url, j.listing_confidence;
$$;

revoke all on function public.claim_listings_to_check(integer, interval) from public, anon, authenticated;
grant execute on function public.claim_listings_to_check(integer, interval) to service_role;

-- Companies whose live jobs nobody has confirmed lately: the import crashed, the
-- board refused, or the list is cut short. It reads the outcome, so it does not
-- need to know which.
create or replace function public.companies_unconfirmed(
  p_days integer default 14,
  p_at_least integer default 50
)
returns table (company_name text, unconfirmed bigint, oldest timestamptz)
language sql
stable
set search_path = ''
as $$
  select j.company_name, count(*), min(j.last_verified_live_at)
    from public.jobs as j
   where public.listing_is_live(j)
     and j.ingestion_source = 'scraper'
     and j.last_verified_live_at < now() - make_interval(days => p_days)
   group by j.company_name
  having count(*) >= p_at_least
   order by count(*) desc;
$$;

revoke all on function public.companies_unconfirmed(integer, integer) from public, anon, authenticated;
grant execute on function public.companies_unconfirmed(integer, integer) to service_role;

commit;

notify pgrst, 'reload schema';
