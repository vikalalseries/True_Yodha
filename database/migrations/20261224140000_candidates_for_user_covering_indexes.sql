-- Speed up public.candidates_for_user from 7-25s/seat to sub-second (R1 / §50).
--
-- Measured live EXPLAIN (ANALYZE, BUFFERS) on 2026-12-24 (24,661 ms):
--   1. `pool` did a full Seq Scan of public.jobs (67,679 rows, 209 MB heap)
--      only to discard ~87% of rows lacking skill overlap or role_family match.
--   2. `overlap` did a Bitmap Heap Scan on public.job_skills (4,349 heap blocks,
--      3,984 ms) solely to read 1-byte `is_primary` absent from (skill_id, job_id).
--
-- Fix (additive, reversible):
--   1. Covering index on job_skills(skill_id, job_id) INCLUDE (is_primary) so
--      `overlap` is an Index-Only Scan.
--   2. Partial covering index on live public.jobs(job_id) INCLUDE (...) for the
--      small metadata columns candidates_for_user reads (no job_description/vectors).
--   3. Invert drive order: union `overlap` job_ids with `idx_jobs_live_role_family`
--      first, then fetch ONLY those candidates through the partial covering index.
--
-- Reversible:
--   DROP INDEX IF EXISTS public.idx_jobs_live_candidates_cover;
--   DROP INDEX IF EXISTS public.idx_job_skills_skill_job_primary;
--   and re-run 20260928120000_level_admission_has_no_floor.sql.

create index if not exists idx_job_skills_skill_job_primary
    on public.job_skills (skill_id, job_id)
    include (is_primary);

create index if not exists idx_jobs_live_candidates_cover
    on public.jobs (job_id)
    include (
        company_name,
        job_title,
        role_family,
        career_band,
        location_country,
        min_years_experience,
        max_years_experience,
        seniority_level,
        last_conclusive_verification_at,
        ingested_at
    )
    where is_active is true
      and listing_confidence = 'active'
      and apply_url is not null;

create or replace function public.candidates_for_user(
    p_user_id uuid,
    p_limit int default 40
)
returns table (
    job_id text, score numeric, overlap int,
    on_direction boolean, level_stated boolean, checked_recently boolean
)
language plpgsql
stable
set search_path = ''
as $$
declare
    v_years numeric; v_years_unknown boolean;
    v_families text[]; v_bands text[]; v_countries text[]; v_skills int[];
    v_lo numeric; v_hi numeric; v_centre numeric;
    v_per_company int := 2;
    v_senior_tags text[] := array['senior','lead','principal','staff','executive','director'];
    v_decided text[];
begin
    select coalesce(p.years_experience, 0)::numeric,
           (p.years_experience is null),
           coalesce(p.target_role_titles, array[]::text[]),
           case when cardinality(coalesce(p.explored_career_bands, array[]::text[])) = 0
                then array['engineering_data','business_product_operations',
                           'research_people_public_impact','design_creative']
                else p.explored_career_bands end,
           coalesce(p.target_location_countries, array[]::text[])
      into v_years, v_years_unknown, v_families, v_bands, v_countries
      from public.user_profiles p where p.id = p_user_id;
    if not found then return; end if;

    if not v_years_unknown then
        v_lo := v_years - 1; v_hi := v_years + 1;
    else
        select lo, hi into v_lo, v_hi from (values
            ('intern', 0, 1), ('entry', 0, 2), ('mid', 2, 5),
            ('senior', 5, 8), ('lead', 8, 12), ('executive', 12, 40)
        ) as b(band, lo, hi)
        where b.band = lower(coalesce(
            (select target_seniority from public.user_profiles where id = p_user_id), ''));
        if v_lo is null then v_lo := 0; v_hi := 40; end if;
    end if;
    v_centre := (v_lo + v_hi) / 2;

    select array_agg(us.skill_id) into v_skills
      from public.user_skills us join public.skills s on s.id = us.skill_id
     where us.user_id = p_user_id and coalesce(s.skill_kind, '') <> 'soft';
    v_skills := coalesce(v_skills, array[]::int[]);

    select coalesce(array_agg(d.jid), array[]::text[]) into v_decided
      from (
        select x.job_id as jid from public.user_dismissed_job_cards x where x.user_id = p_user_id
        union
        select a.job_id as jid from public.job_applications a where a.user_id = p_user_id
      ) d;

    return query
    with overlap as (
        select js.job_id as jid, count(*)::int as n_hits,
               sum(case when js.is_primary then 2 else 1 end)::numeric as weighted
        from public.job_skills js
        where js.skill_id = any(v_skills)
        group by js.job_id
    ),
    candidate_ids as (
        select o.jid from overlap o
        union
        select j.job_id as jid
        from public.jobs j
        where public.listing_is_live(j)
          and j.role_family is not null
          and j.role_family = any(v_families)
    ),
    pool as (
        select j.job_id as jid, j.role_family, j.location_country, j.company_name,
               j.job_title, j.min_years_experience as lo, j.max_years_experience as hi,
               j.seniority_level as tag,
               j.last_conclusive_verification_at as checked_at, j.ingested_at
        from candidate_ids cid
        join public.jobs j on j.job_id = cid.jid
        where public.listing_is_live(j)
          and j.apply_url is not null
          and (
              j.career_band = any(v_bands)
              or (j.career_band is null and j.role_family = any(v_families))
          )
          and (cardinality(v_countries) = 0 or j.location_country = any(v_countries))
    ),
    cand as (
        select * from pool p
        where p.job_title !~* '(intern|trainee|graduate|campus|fresher|apprentice)'
          and coalesce(p.lo, 0)::numeric <= v_hi
          and not (p.lo is null and p.hi is null
                   and lower(coalesce(p.tag, '')) = any(v_senior_tags)
                   and v_centre < 5)
          and not (p.jid = any(v_decided))
    ),
    scored as (
        select c.jid, c.company_name, c.job_title,
               (coalesce(o.weighted, 0)
                + case when c.checked_at > now() - interval '7 days' then 1 else 0 end
                + case when c.ingested_at > now() - interval '14 days' then 1 else 0 end)::numeric as sc,
               coalesce(o.n_hits, 0)::int as n_hits,
               null::boolean as on_dir,
               (c.lo is not null or c.hi is not null) as lvl_stated,
               (c.checked_at > now() - interval '7 days') as chk
        from cand c
        left join overlap o on o.jid = c.jid
        where (coalesce(o.n_hits, 0) > 0 or c.role_family = any(v_families))
    ),
    deduped as (
        select s.*, row_number() over (
                 partition by lower(coalesce(s.company_name,'')), lower(coalesce(s.job_title,''))
                 order by s.sc desc, s.jid) as same_title
        from scored s
    ),
    ranked as (
        select d.*, row_number() over (
                 partition by lower(coalesce(d.company_name,''))
                 order by d.sc desc, d.jid) as per_company
        from deduped d where d.same_title = 1
    )
    select r.jid, r.sc, r.n_hits, r.on_dir, r.lvl_stated, r.chk
    from ranked r
    where r.per_company <= v_per_company
    order by r.sc desc, r.jid
    limit greatest(p_limit, 0);
end;
$$;

revoke all on function public.candidates_for_user(uuid, int) from public, anon;
grant execute on function public.candidates_for_user(uuid, int) to authenticated, service_role;

notify pgrst, 'reload schema';
