-- One company takes at most half a check round. Spec #81.
--
-- The first round in production claimed 120 listings and 118 were NXP's, whose
-- board refuses every request. The round stopped asking after five refusals, as
-- it should, and nobody else was checked. The oldest confirmations belong to the
-- boards that never answer, so oldest-first alone hands them every round.
--
-- Half of 120 an hour still walks all of Accenture's 9,663 in a week.
--
-- Reverse: re-run `claim_listings_to_check` from 20261223230000.

begin;

set local lock_timeout = '5s';

create or replace function public.claim_listings_to_check(
  p_limit integer default 120,
  p_older_than interval default interval '10 days'
)
returns table (job_id text, job_title text, apply_url text, listing_confidence text)
language sql
set search_path = ''
as $$
  -- Each arm walks idx_jobs_listing_confidence from its old end and stops early,
  -- so the hourly claim never reads the whole backlog. It looks at five rounds'
  -- worth, enough to see past a board that never answers.
  with shown as (
    select j.job_id, j.company_name, j.last_verified_live_at as confirmed
      from public.jobs as j
     where public.listing_is_live(j)
       and j.last_verified_live_at < now() - p_older_than
       and j.ingestion_source = 'scraper' and j.apply_url like 'http%'
       and (j.last_verification_attempt_at is null
            or j.last_verification_attempt_at < now() - interval '1 day')
     order by j.last_verified_live_at asc
     limit 5 * greatest(1, least(p_limit, 500))
  ),
  hidden as (
    select j.job_id, j.company_name, j.last_verified_live_at as confirmed
      from public.jobs as j
     where j.listing_confidence = 'uncertain' and j.is_active is true
       and (j.last_verified_live_at is null or j.last_verified_live_at < now() - p_older_than)
       and j.ingestion_source = 'scraper' and j.apply_url like 'http%'
       and (j.last_verification_attempt_at is null
            or j.last_verification_attempt_at < now() - interval '1 day')
     order by j.last_verified_live_at desc
     limit 5 * greatest(1, least(p_limit, 500))
  ),
  queue as (
    -- About to be hidden, then never confirmed, then simply old.
    select s.job_id, s.company_name, s.confirmed,
           case when s.confirmed < now() - interval '25 days' then 0 else 2 end as turn
      from shown as s
    union all
    select h.job_id, h.company_name, h.confirmed, 1 from hidden as h
  ),
  fair as (
    select q.*, row_number() over (
             partition by q.company_name order by q.turn, q.confirmed asc nulls first, q.job_id
           ) as place
      from queue as q
  ),
  due as (
    select f.job_id
      from fair as f
     where f.place <= greatest(1, least(p_limit, 500) / 2)
     order by f.turn, f.confirmed asc nulls first, f.job_id
     limit greatest(1, least(p_limit, 500))
  )
  update public.jobs as j
     set last_verification_attempt_at = now()
    from due
   where j.job_id = due.job_id
  returning j.job_id, j.job_title, j.apply_url, j.listing_confidence;
$$;

commit;
