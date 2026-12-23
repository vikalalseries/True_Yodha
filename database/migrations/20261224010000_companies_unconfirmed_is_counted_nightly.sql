-- The company count is taken once a night, not on a health check. Spec #81.
--
-- `companies_unconfirmed` read every live job older than 14 days from the heap:
-- 10.9 s cold on 2026-12-24, over PostgREST's 8 s limit. /health logged a failed
-- read and showed two alerts of three, so the one that names a company could
-- never have fired.
--
-- `hide_unconfirmed_listings` already runs nightly in the database and already
-- has a heartbeat that opens `listing_age` when it stops. It now takes the count
-- too and keeps it in the same row. The function /health calls returns it.
--
-- Reverse: re-run both function bodies from 20261223230000.

begin;

set local lock_timeout = '5s';

create or replace function public.hide_unconfirmed_listings(p_max_share numeric default 0.10)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_live      integer;
  v_due       text[];
  v_hiding    integer;
  v_result    jsonb;
  v_companies jsonb;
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

  -- 50 or more live jobs nobody confirmed for 14 days: the import crashed, the
  -- board refused, or the list is cut short. The outcome does not say which.
  select coalesce(jsonb_agg(to_jsonb(c) order by c.unconfirmed desc), '[]'::jsonb)
    into v_companies
    from (
      select j.company_name, count(*) as unconfirmed, min(j.last_verified_live_at) as oldest
        from public.jobs as j
       where public.listing_is_live(j)
         and j.ingestion_source = 'scraper'
         and j.last_verified_live_at < now() - interval '14 days'
       group by j.company_name
      having count(*) >= 50
    ) as c;

  insert into public.listing_upkeep as u (step, ran_at, result)
  values ('hide_unconfirmed', now(), v_result || jsonb_build_object('companies', v_companies))
  on conflict (step) do update set ran_at = excluded.ran_at, result = excluded.result;
  return v_result || jsonb_build_object('companies', v_companies);
end;
$$;

drop function if exists public.companies_unconfirmed(integer, integer);
create or replace function public.companies_unconfirmed()
returns table (company_name text, unconfirmed bigint, oldest timestamptz)
language sql
stable
set search_path = ''
as $$
  select c.company_name, c.unconfirmed, c.oldest
    from public.listing_upkeep as u,
         jsonb_to_recordset(u.result -> 'companies')
           as c(company_name text, unconfirmed bigint, oldest timestamptz)
   where u.step = 'hide_unconfirmed'
   order by c.unconfirmed desc;
$$;

revoke all on function public.companies_unconfirmed() from public, anon, authenticated;
grant execute on function public.companies_unconfirmed() to service_role;

commit;

notify pgrst, 'reload schema';
