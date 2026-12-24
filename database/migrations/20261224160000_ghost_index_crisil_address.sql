-- Ghost Job Index: a 404 from the wrong address is a fact about the address.
--
-- close_evidence_is_admissible already throws out Workday closes read at an
-- address missing its site segment. CRISIL has the same defect in another form:
-- the verifier asked career.crisil.com/job/<slug>, while every listing lives at
-- career.crisil.com/crisil/job/<slug>. Measured 2026-12-24: 1,271 CRISIL-address
-- closes on 580 listings, all on the short address, none on the real one. Eight
-- sampled roles answered 404 on the short address and 200 on their own.
--
-- What it cost: 187 of the 253 roles the index called "still advertised"
-- (BFSI 57.6%, overall 34.3%) were CRISIL roles that had never been checked.
--
-- Additive to the rule. Reverse: re-apply the body from
-- 20260905_ghost_index_foundation.sql, then select refresh_ghost_index().

create or replace function public.close_evidence_is_admissible(p_evidence jsonb)
 returns boolean
 language sql
 immutable
 set search_path to 'public', 'pg_temp'
as $function$
  select not (
    (
      coalesce(p_evidence ->> 'provider', '') = 'workday'
      and coalesce(p_evidence ->> 'final_url', '') ~ 'myworkdayjobs\.com/job/'
    )
    or coalesce(p_evidence ->> 'final_url', '') ~ '^https?://career\.crisil\.com/job/'
  );
$function$;

select public.refresh_ghost_index();
select public.refresh_sector_panel();

notify pgrst, 'reload schema';
