-- One company's live jobs, best match for some words first (Spec #79, Myro Mentor).
--
-- "Apply to the Morgan Stanley product job in Mumbai" found nothing on
-- 2026-12-25 while 13 such jobs were live: `search_live_jobs` matches titles,
-- so a company's name was read as words of a title and jobs at other companies
-- came back. `public.jobs` cannot answer it either (7,092 ms for Axis Bank,
-- 35,388 ms for Accenture, reading every row the company has).
--
-- Reads `job_search_index` through `job_search_index_live_company_role`. One
-- row per role and place, like every other list (#82). A job matching more of
-- the words comes first (a word in the title counts double), then the newest;
-- no words means the newest.
--
-- Additive & reversible:
--   DROP FUNCTION IF EXISTS public.search_company_jobs(text, text[], integer);

create or replace function public.search_company_jobs(
    p_company text,
    p_terms   text[]  default null,
    p_limit   integer default 60
)
returns table(
    job_id           text,
    job_title        text,
    company_name     text,
    location_city    text,
    location_country text,
    location_mode    text,
    first_seen       integer
)
language sql
stable
set search_path to ''
as $function$
    with words as (
        select distinct lower(btrim(t)) as word
        from unnest(coalesce(p_terms, array[]::text[])) as t
        where length(btrim(coalesce(t, ''))) > 1
    ), hit as (
        select i.job_id, i.role_key, i.first_seen,
               (select coalesce(sum(case when strpos(i.title_lower, w.word) > 0 then 2
                                         when strpos(lower(i.search_blob), w.word) > 0 then 1
                                         else 0 end), 0) from words w) as matched
        from public.job_search_index i
        where i.live
          and lower(btrim(i.company_name)) = lower(btrim(p_company))
    ), one as (
        select distinct on (h.role_key) h.job_id, h.first_seen, h.matched
        from hit h
        where h.matched > 0 or not exists (select 1 from words)
        order by h.role_key, h.matched desc, h.first_seen desc nulls last, h.job_id
    ), page as (
        select o.* from one o
        order by o.matched desc, o.first_seen desc nulls last, o.job_id
        limit least(greatest(coalesce(p_limit, 60), 1), 120)
    )
    select j.job_id, j.job_title, j.company_name, j.location_city,
           j.location_country::text, j.location_mode::text, j.first_seen
    from page p
    join public.jobs j on j.job_id = p.job_id
    order by p.matched desc, p.first_seen desc nulls last, p.job_id;
$function$;

revoke all on function public.search_company_jobs(text, text[], integer) from public, anon, authenticated;
grant execute on function public.search_company_jobs(text, text[], integer) to service_role;

notify pgrst, 'reload schema';
