-- Company page lists roles with their openings (Spec #82, step R5).
--
-- Previously `company_open_roles_page` returned raw `public.jobs` rows ordered
-- by `job_id`, so multi-city employers like Axis Bank showed thousands of repeat
-- cards (9,356 listings across 700 distinct roles).
--
-- Additive `public.company_roles_page(p_company, p_limit, p_offset)` keeps the
-- one-hop RPC seam while grouping live openings by `job_search_index.role_key`
-- (with a live `public.jobs` fallback for a brand-new employer not yet in the
-- hourly matview):
--   * One row per role, ordered by `openings DESC`, latest confirmed DESC.
--   * Representative opening: has JD (>=300 chars), then most recently confirmed,
--     then newest `first_seen`, then deterministic `job_id`.
--   * Returns `openings` (per role), `role_total` (distinct roles), and
--     `total_count` (total live openings across the company).
--
-- Measured live on Axis Bank (2026-12-24, 9,356 openings / 700 roles):
--   3,368 ms (Seq Scan) -> 341 ms with `job_search_index_live_company_role`,
--   and cached 24h in Redis by `company_page_cache`.
--
-- Additive & reversible:
--   DROP FUNCTION IF EXISTS public.company_roles_page(text, integer, integer);
--   DROP INDEX IF EXISTS public.job_search_index_live_company_role;

do $$
begin
    if to_regclass('public.job_search_index_live_company_role') is null then
        execute $idx$
            create index job_search_index_live_company_role
                on public.job_search_index (lower(btrim(company_name)), role_key)
                include (job_id, has_jd, last_verified_live_at, first_seen)
                where live
        $idx$;
    end if;
end $$;

create or replace function public.company_roles_page(
    p_company text,
    p_limit integer,
    p_offset integer
)
returns table(
    job_id text,
    job_title text,
    location text,
    location_raw text,
    location_city text,
    location_country text,
    location_mode text,
    location_quality text,
    total_count bigint,
    primary_skills text[],
    openings integer,
    role_total bigint
)
language sql
stable security definer
set search_path to ''
as $function$
    with indexed as (
        select i.role_key,
               count(*)::integer as openings,
               (array_agg(
                   i.job_id
                   order by i.has_jd desc,
                            i.last_verified_live_at desc nulls last,
                            i.first_seen desc nulls last,
                            i.job_id asc
               ))[1] as job_id,
               max(i.last_verified_live_at) as latest_confirmed
        from public.job_search_index i
        where i.live
          and lower(btrim(i.company_name)) = lower(btrim(p_company))
        group by i.role_key
    ), fallback as (
        -- Runs only for a brand-new company not yet in the hourly search index.
        select public.job_role(j.job_title, j.location_city, j.role_detail) as role_key,
               count(*)::integer as openings,
               (array_agg(
                   j.job_id
                   order by (length(btrim(coalesce(j.job_description, ''))) >= 300) desc,
                            j.last_verified_live_at desc nulls last,
                            j.first_seen desc nulls last,
                            j.job_id asc
               ))[1] as job_id,
               max(j.last_verified_live_at) as latest_confirmed
        from public.jobs j
        where not exists (select 1 from indexed)
          and lower(btrim(j.company_name)) = lower(btrim(p_company))
          and public.listing_is_live(j)
        group by 1
    ), roles as (
        select role_key, openings, job_id, latest_confirmed from indexed
        union all
        select role_key, openings, job_id, latest_confirmed from fallback
    ), totals as (
        select count(*)::bigint as role_total,
               coalesce(sum(openings), 0)::bigint as opening_total
        from roles
    ), page as (
        select r.job_id, r.openings, r.latest_confirmed
        from roles r
        order by r.openings desc, r.latest_confirmed desc nulls last, r.job_id asc
        limit least(greatest(coalesce(p_limit, 50), 1), 101)
        offset least(greatest(coalesce(p_offset, 0), 0), 10000)
    )
    select j.job_id,
           j.job_title,
           j.location,
           j.location_raw,
           j.location_city,
           j.location_country,
           j.location_mode,
           j.location_quality,
           t.opening_total as total_count,
           coalesce(skills.names, '{}'::text[]) as primary_skills,
           p.openings,
           t.role_total
    from page p
    join public.jobs j on j.job_id = p.job_id
    cross join totals t
    left join lateral (
        select array_agg(ranked.display_name order by ranked.rn) as names
        from (
            select s.display_name,
                   row_number() over (
                       order by js.required_level desc nulls last, s.display_name
                   ) as rn
            from public.job_skills js
            join public.skills s on s.id = js.skill_id
            where js.job_id = p.job_id
              and js.is_primary
              and btrim(coalesce(s.display_name, '')) <> ''
        ) ranked
        where ranked.rn <= 5
    ) skills on true
    order by p.openings desc, p.latest_confirmed desc nulls last, j.job_id asc;
$function$;

revoke all on function public.company_roles_page(text, integer, integer) from public, anon, authenticated;
grant execute on function public.company_roles_page(text, integer, integer)
    to service_role;

notify pgrst, 'reload schema';
