-- One card per role, in any city. Spec #82, step R2.
--
-- Until now a role was one card per city, so a person open to several cities read
-- "Business Development Executive" at Axis once in each of them.
--
-- * `job_search_index.openings` is how many openings the job's role has open now,
--   counted when the index is rebuilt: after each publish, and at least daily.
--   `openings(jobs)` gives it for a row read from `jobs`, so a list learns it in the
--   read it already makes.
-- * `role_openings(job, person)` is the job page's choice of cities: one opening to
--   stand for each city, and how many there are now.
-- * A pass is on the role. `pass_on_role` writes which role it was, because the
--   listing is deleted later (207 of the 239 passes to date name a job that is
--   gone). Passing is not reporting a dead link or clearing a saved job: those
--   are about one opening, and still write the job alone.
-- * `candidates_for_user` does not offer a role they passed on.
-- * `role_key(jobs)` loses its `set search_path`. With it Postgres could not see
--   inside the function, so it was handed the whole row, description and all. Both
--   names in it are schema-qualified, which is what the setting was for.
--
-- The index is built beside the live one and swapped, so search never waits. A swap
-- takes every index on the old one with it: `job_search_index_live_company_role`
-- (20261224232000) was lost this way for six minutes when this was applied, and is
-- built here with the rest.
--
-- Reverse: drop `openings(jobs)`, `openings_of`, `role_openings` and `pass_on_role`,
-- recreate `role_key(jobs)` and the index from 20261224180000 and
-- `candidates_for_user` from the migration before this one, then drop the two
-- columns.

begin;

set local lock_timeout = '5s';

alter table public.user_dismissed_job_cards
  add column if not exists company_name text,
  add column if not exists role_key text;

comment on column public.user_dismissed_job_cards.role_key is
  'With company_name, the role a person passed on (#82). Null when only this one listing was dismissed.';

create or replace function public.pass_on_role(p_job_id text)
returns void
language sql
security invoker
set search_path = ''
as $$
  insert into public.user_dismissed_job_cards (user_id, job_id, company_name, role_key)
  select auth.uid(), passed.job_id, j.company_name,
         case when j.job_id is not null then public.job_role(j.job_title, j.location_city, j.role_detail) end
    from (select p_job_id as job_id) passed
    left join public.jobs j on j.job_id = passed.job_id
  on conflict (user_id, job_id) do update
     set company_name = coalesce(excluded.company_name, user_dismissed_job_cards.company_name),
         role_key = coalesce(excluded.role_key, user_dismissed_job_cards.role_key)
$$;

revoke all on function public.pass_on_role(text) from public, anon;
grant execute on function public.pass_on_role(text) to authenticated, service_role;

create or replace function public.role_key(j public.jobs)
returns text
language sql
stable
parallel safe
as $$ select public.job_role(j.job_title, j.location_city, j.role_detail) $$;

-- Counted on the finished rows. A window over `jobs` sorts every description with
-- its row, and ran past the two-minute limit a rebuild has.
create materialized view public.job_search_next as
with listed as materialized (
select j.job_id,
       (((((((coalesce(j.job_title, '') || ' | ') || coalesce(j.company_name, '')) || ' | ')
         || coalesce(j.location_city, '')) || ' | ') || coalesce(j.location_country::text, '')) || ' | ')
         || coalesce(j.role_domain, '') as search_blob,
       j.first_seen,
       public.listing_is_live(j) as live,
       length(btrim(coalesce(j.job_description, ''))) >= 300 as has_jd,
       public.title_words(j.job_title) as title_words,
       public.title_words(coalesce(j.location_city, '') || ' ' || coalesce(j.location_country::text, '')) as place_words,
       j.role_family,
       j.company_name,
       lower(btrim(coalesce(j.location_country::text, ''))) as country,
       lower(btrim(coalesce(j.location_mode::text, ''))) as mode,
       j.min_years_experience,
       j.max_years_experience,
       lower(btrim(coalesce(j.seniority_level, ''))) as seniority,
       j.last_verified_live_at,
       regexp_replace(lower(btrim(coalesce(j.job_title, ''))), '\s+', ' ', 'g') as title_lower,
       public.job_role(j.job_title, j.location_city, j.role_detail) as role_key
  from public.jobs j
), open_now as (
select company_name, role_key, count(*)::integer as openings
  from listed
 where live
 group by company_name, role_key
)
select listed.*, coalesce(open_now.openings, 0) as openings
  from listed
  left join open_now
    on open_now.company_name = listed.company_name
   and open_now.role_key = listed.role_key;

create unique index job_search_next_job_id on public.job_search_next (job_id);
create index job_search_next_blob_trgm on public.job_search_next using gin (search_blob public.gin_trgm_ops);
create index job_search_next_first_seen on public.job_search_next (first_seen desc nulls last);
create index job_search_next_live_title_words on public.job_search_next using gin (title_words) where live;
create index job_search_next_live_place_words on public.job_search_next using gin (place_words) where live;
create index job_search_next_pile_family on public.job_search_next (role_family, last_verified_live_at desc) where live;
create index job_search_next_live_title_lower_trgm on public.job_search_next using gin (title_lower public.gin_trgm_ops) where live;
create index job_search_next_live_company_role on public.job_search_next (lower(btrim(company_name)), role_key)
  include (job_id, has_jd, last_verified_live_at, first_seen) where live;

analyze public.job_search_next;

revoke all on public.job_search_next from anon, authenticated;
grant all on public.job_search_next to service_role;

drop materialized view public.job_search_index;
alter materialized view public.job_search_next rename to job_search_index;
alter index public.job_search_next_job_id rename to job_search_index_job_id;
alter index public.job_search_next_blob_trgm rename to job_search_index_blob_trgm;
alter index public.job_search_next_first_seen rename to job_search_index_first_seen;
alter index public.job_search_next_live_title_words rename to job_search_index_live_title_words;
alter index public.job_search_next_live_place_words rename to job_search_index_live_place_words;
alter index public.job_search_next_pile_family rename to job_search_index_pile_family;
alter index public.job_search_next_live_title_lower_trgm rename to job_search_index_live_title_lower_trgm;
alter index public.job_search_next_live_company_role rename to job_search_index_live_company_role;

-- The index is private to the service, so the count is read through a function that
-- takes only a job id. `openings(jobs)` is the name PostgREST offers a select.
create or replace function public.openings_of(p_job_id text)
returns integer
language sql
stable
security definer
set search_path = ''
as $$ select s.openings from public.job_search_index s where s.job_id = p_job_id $$;

create or replace function public.openings(j public.jobs)
returns integer
language sql
stable
as $$ select public.openings_of(j.job_id) $$;

revoke all on function public.openings_of(text) from public;
revoke all on function public.openings(public.jobs) from public;
grant execute on function public.openings_of(text) to anon, authenticated, service_role;
grant execute on function public.openings(public.jobs) to anon, authenticated, service_role;

create or replace function public.role_openings(p_job_id text, p_user_id uuid)
returns table(
    job_id text,
    openings integer,
    location text,
    location_city text,
    location_country text,
    location_mode text,
    location_states text[]
)
language sql
stable
security definer
set search_path = ''
as $$
  with wanted as (
    select j.company_name, public.job_role(j.job_title, j.location_city, j.role_detail) as role_key
      from public.jobs j
     where j.job_id = p_job_id
  ), standing as (
    -- For each city: the opening they are on, then one judged for them, then one
    -- with a description, then the last confirmed.
    select o.*,
           row_number() over (
             partition by o.place
             order by (o.job_id = p_job_id) desc, o.judged desc, o.has_jd desc,
                      o.last_verified_live_at desc nulls last, o.job_id
           ) as turn,
           (count(*) over (partition by o.place))::integer as openings
      from (
        select j.job_id, j.location, j.location_city, j.location_country, j.location_mode,
               j.location_states, j.last_verified_live_at,
               lower(btrim(coalesce(nullif(btrim(j.location_city), ''), j.location, ''))) as place,
               coalesce(s.has_jd, false) as has_jd,
               exists (select 1 from public.user_job_matches m
                        where m.user_id = p_user_id and m.job_id = j.job_id) as judged
          from wanted
          join public.jobs j
            on j.is_active
           and j.company_name = wanted.company_name
           and public.job_role(j.job_title, j.location_city, j.role_detail) = wanted.role_key
          left join public.job_search_index s on s.job_id = j.job_id
         where public.listing_is_live(j)
      ) o
  )
  select s.job_id, s.openings, s.location, s.location_city, s.location_country::text,
         s.location_mode::text, s.location_states
    from standing s
   where s.turn = 1
   order by s.openings desc, s.place
$$;

revoke all on function public.role_openings(text, uuid) from public, anon, authenticated;
grant execute on function public.role_openings(text, uuid) to service_role;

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
               j.last_conclusive_verification_at as checked_at, j.ingested_at,
               j.location_city, j.role_detail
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
          -- A pass is on the role, so its other cities go with it.
          and not exists (
              select 1 from public.user_dismissed_job_cards x
               where x.user_id = p_user_id and x.company_name = p.company_name
                 and x.role_key = public.job_role(p.job_title, p.location_city, p.role_detail))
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

commit;

notify pgrst, 'reload schema';
