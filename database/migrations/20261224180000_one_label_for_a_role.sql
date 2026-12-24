-- One label says which jobs are the same role. Spec #82, step R1.
--
-- Myro merged repeats by `title_words`, which drops short words and cuts long
-- ones: "AI / ML Engineer" and "BI Engineer" were one card, and so were
-- "Developer L1" and "Developer L4". On 2026-12-24, 1,280 cards hid 3,849 other
-- titles. And where the employer writes the skill in the text, not the title, a
-- Java job hid behind an SAP one.
--
-- * `job_role(title, city, detail)` is the one definition: the title without its
--   own city or any job code, plus the skill and years the job states.
-- * `jobs.role_detail` (20261224170000) holds that skill and years.
-- * `job_search_index.role_key` stores the answer, hourly. `role_key(jobs)` is the
--   same answer for a row read from `jobs`.
-- * `title_scan` and `search_live_jobs` show one job per company, role and place.
--   `title_scan` keeps the copy a person was already judged on (`p_prefer`), so a
--   repeat posting is not judged again because it was confirmed later.
--
-- The index is built beside the live one and swapped, so search never waits.
--
-- Reverse: drop `role_key(jobs)`, recreate the index and `title_scan` from
-- 20261213110000 and `search_live_jobs` from 20261213202000, then drop
-- `job_role`.

begin;

set local lock_timeout = '5s';

create or replace function public.job_role(p_title text, p_city text, p_detail text)
returns text
language sql
immutable
parallel safe
set search_path = ''
as $$
  select coalesce(
           (select string_agg(word, ' ' order by place)
              from regexp_split_to_table(lower(coalesce(p_title, '')), '[^a-z0-9+#]+')
                   with ordinality as title(word, place)
             where word <> ''
               and word <> all (regexp_split_to_array(lower(coalesce(p_city, '')), '[^a-z0-9+#]+'))
               -- "L3" is part of the role. "R00352050" is a job code.
               and word !~ '[0-9].*[0-9].*[0-9]'),
           lower(btrim(coalesce(p_title, '')))
         )
         || coalesce(' | ' || nullif(lower(btrim(p_detail)), ''), '')
$$;

create or replace function public.role_key(j public.jobs)
returns text
language sql
stable
parallel safe
set search_path = ''
as $$ select public.job_role(j.job_title, j.location_city, j.role_detail) $$;

revoke all on function public.job_role(text, text, text) from public;
revoke all on function public.role_key(public.jobs) from public;
grant execute on function public.job_role(text, text, text) to anon, authenticated, service_role;
grant execute on function public.role_key(public.jobs) to anon, authenticated, service_role;

create materialized view public.job_search_next as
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
  from public.jobs j;

create unique index job_search_next_job_id on public.job_search_next (job_id);
create index job_search_next_blob_trgm on public.job_search_next using gin (search_blob public.gin_trgm_ops);
create index job_search_next_first_seen on public.job_search_next (first_seen desc nulls last);
create index job_search_next_live_title_words on public.job_search_next using gin (title_words) where live;
create index job_search_next_live_place_words on public.job_search_next using gin (place_words) where live;
create index job_search_next_pile_family on public.job_search_next (role_family, last_verified_live_at desc) where live;
create index job_search_next_live_title_lower_trgm on public.job_search_next using gin (title_lower public.gin_trgm_ops) where live;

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

-- A new argument is a new function, so the old one goes: two would be ambiguous.
drop function if exists public.title_scan(text[], text[], text[], text[], numeric, numeric, text[], integer);

create or replace function public.title_scan(
    p_positive text[],
    p_negative text[] default null,
    p_boost text[] default null,
    p_countries text[] default null,
    p_year_hi numeric default null,
    p_centre numeric default null,
    p_companies text[] default null,
    p_per_company integer default null,
    p_prefer text[] default null
)
returns table(
    job_id text,
    company_name text,
    title_score numeric,
    hit_count integer,
    boosted boolean,
    has_jd boolean,
    last_verified_live_at timestamptz
)
language plpgsql
stable
security definer
set search_path = ''
set plan_cache_mode = force_custom_plan
as $$
declare
  v_pos_likes text[];
  v_pos_short_re text;
  v_neg_likes text[];
  v_neg_short_re text;
  v_boost_likes text[];
  v_boost_short_re text;
  v_pos_phrases text[];
  v_pos_is_short boolean[];
  v_pos_weights numeric[];
begin
  select coalesce(array_agg(norm), array[]::text[]),
         coalesce(array_agg(norm ~ '^[a-z0-9]{2,3}$'), array[]::boolean[]),
         coalesce(array_agg(
           case
             when cardinality(string_to_array(norm, ' ')) >= 3 then 3.5::numeric
             when cardinality(string_to_array(norm, ' ')) = 2 then 2.5::numeric
             else 1.0::numeric
           end
         ), array[]::numeric[])
    into v_pos_phrases, v_pos_is_short, v_pos_weights
    from (
      select distinct regexp_replace(lower(btrim(coalesce(p, ''))), '\s+', ' ', 'g') as norm
        from unnest(coalesce(p_positive, array[]::text[])) as p
    ) raw
   where length(norm) >= 2;

  if cardinality(v_pos_phrases) = 0 then
    return;
  end if;

  select coalesce(array_agg(
           '%' || replace(replace(replace(norm, '\', '\\'), '%', '\%'), '_', '\_') || '%'
         ), array[]::text[])
    into v_pos_likes
    from unnest(v_pos_phrases, v_pos_is_short) as u(norm, is_short)
   where not u.is_short;

  v_pos_short_re := public.title_phrase_regex(p_positive);

  select coalesce(array_agg(
           '%' || replace(replace(replace(norm, '\', '\\'), '%', '\%'), '_', '\_') || '%'
         ), array[]::text[])
    into v_neg_likes
    from (
      select distinct regexp_replace(lower(btrim(coalesce(p, ''))), '\s+', ' ', 'g') as norm
        from unnest(coalesce(p_negative, array[]::text[])) as p
    ) raw
   where length(norm) >= 2
     and not (norm ~ '^[a-z0-9]{2,3}$');

  v_neg_short_re := public.title_phrase_regex(p_negative);

  select coalesce(array_agg(
           '%' || replace(replace(replace(norm, '\', '\\'), '%', '\%'), '_', '\_') || '%'
         ), array[]::text[])
    into v_boost_likes
    from (
      select distinct regexp_replace(lower(btrim(coalesce(p, ''))), '\s+', ' ', 'g') as norm
        from unnest(coalesce(p_boost, array[]::text[])) as p
    ) raw
   where length(norm) >= 2
     and not (norm ~ '^[a-z0-9]{2,3}$');

  v_boost_short_re := public.title_phrase_regex(p_boost);

  return query
  with matched as (
    select s.job_id as id,
           s.company_name,
           s.title_lower,
           s.role_key,
           s.place_words,
           s.has_jd,
           s.last_verified_live_at
      from public.job_search_index s
     where s.live
       and (
         (cardinality(v_pos_likes) > 0 and s.title_lower like any(v_pos_likes))
         or (v_pos_short_re is not null and s.title_lower ~ v_pos_short_re)
       )
       and not (cardinality(v_neg_likes) > 0 and s.title_lower like any(v_neg_likes))
       and not (v_neg_short_re is not null and s.title_lower ~ v_neg_short_re)
       and (cardinality(coalesce(p_companies, array[]::text[])) = 0 or s.company_name = any(p_companies))
       and (
         cardinality(coalesce(p_countries, array[]::text[])) = 0
         or s.country = any(p_countries)
         or (s.country = '' and s.mode in ('remote', 'hybrid'))
       )
       and (
         p_year_hi is null
         or (
           case
             when s.min_years_experience is null and s.max_years_experience is null then
               not (
                 s.seniority = any(array['senior','lead','principal','staff','executive','director'])
                 and coalesce(p_centre, 20) < 5
               )
             else coalesce(s.min_years_experience, 0)::numeric <= p_year_hi
           end
         )
       )
  ), once as (
    -- One role, one company, one place: read once.
    select matched.*,
           row_number() over (
             partition by coalesce(matched.company_name, ''), matched.role_key, matched.place_words
             order by (matched.id = any(coalesce(p_prefer, array[]::text[]))) desc,
                      matched.has_jd desc, matched.last_verified_live_at desc nulls last, matched.id
           ) as copy
      from matched
  ), scored as (
    select once.id,
           once.company_name,
           coalesce(sc.total_score, 1.0)::numeric as t_score,
           coalesce(sc.hits, 1)::integer as t_hits,
           (
             (cardinality(v_boost_likes) > 0 and once.title_lower like any(v_boost_likes))
             or (v_boost_short_re is not null and once.title_lower ~ v_boost_short_re)
           ) as is_boosted,
           once.has_jd,
           once.last_verified_live_at
      from once
      cross join lateral (
        select sum(u.w) as total_score, count(*) as hits
          from unnest(v_pos_phrases, v_pos_is_short, v_pos_weights) as u(phrase, is_short, w)
         where (not u.is_short and strpos(once.title_lower, u.phrase) > 0)
            or (u.is_short and once.title_lower ~ ('\m' || u.phrase || '\M'))
      ) sc
     where once.copy = 1
  ), capped as (
    select scored.*,
           row_number() over (
             partition by coalesce(scored.company_name, '')
             order by scored.t_score desc, scored.is_boosted desc, scored.has_jd desc,
                      scored.last_verified_live_at desc nulls last, scored.id
           ) as rn
      from scored
  )
  select capped.id,
         capped.company_name,
         capped.t_score,
         capped.t_hits,
         capped.is_boosted,
         capped.has_jd,
         capped.last_verified_live_at
    from capped
   where (p_per_company is null or capped.rn <= p_per_company)
     and exists (
       select 1
         from public.jobs j
        where j.job_id = capped.id
          and public.listing_is_live(j)
     )
   order by capped.t_score desc, capped.is_boosted desc, capped.has_jd desc,
            capped.last_verified_live_at desc nulls last, capped.id;
end;
$$;

revoke all on function public.title_scan(text[], text[], text[], text[], numeric, numeric, text[], integer, text[]) from public, anon, authenticated;
grant execute on function public.title_scan(text[], text[], text[], text[], numeric, numeric, text[], integer, text[]) to service_role;

create or replace function public.search_live_jobs(
    p_terms     text[],
    p_cities    text[]  default null,
    p_countries text[]  default null,
    p_mode      text    default null,
    p_match_all boolean default true,
    p_limit     integer default 120
)
returns table(
    job_id           text,
    job_title        text,
    company_name     text,
    location_city    text,
    location_country text,
    location_mode    text,
    role_domain      text,
    first_seen       integer,
    locations        text[]
)
language plpgsql
stable
set search_path = 'public'
as $$
declare
    v_join      text := case when coalesce(p_match_all, true) then ' and ' else ' or ' end;
    v_titles    text;
    v_cities    text;
    v_countries text;
    v_mode      text := nullif(lower(btrim(coalesce(p_mode, ''))), '');
    v_limit     integer := greatest(1, least(coalesce(p_limit, 120), 500));
    v_sql       text;
begin
    -- Filter directly on job_search_index.title_lower (backed by
    -- job_search_index_live_title_lower_trgm), live, and mode before PK-joining jobs.
    -- One result per role and place (#82): repeats leave before the window is cut.
    select string_agg(format('s.title_lower like %L', '%' || lower(btrim(t)) || '%'), v_join)
      into v_titles
      from unnest(coalesce(p_terms, array[]::text[])) as t
     where t is not null and length(btrim(t)) > 0;

    if v_titles is null then
        return;
    end if;

    select string_agg(format('s.search_blob ilike %L', '%' || c || '%'), ' or ')
      into v_cities
      from unnest(coalesce(p_cities, array[]::text[])) as c
     where c is not null and length(btrim(c)) > 0;

    select string_agg(format('s.search_blob ilike %L', '%' || c || '%'), ' or ')
      into v_countries
      from unnest(coalesce(p_countries, array[]::text[])) as c
     where c is not null and length(btrim(c)) > 0;

    v_sql := format($f$
        select j.job_id, j.job_title, j.company_name, j.location_city,
               j.location_country::text, j.location_mode::text, j.role_domain,
               j.first_seen, j.locations
          from (
                select newest.job_id, newest.first_seen,
                       row_number() over (
                         partition by newest.company_name, newest.role_key, newest.place_words
                         order by newest.first_seen desc nulls last, newest.job_id
                       ) as copy
                  from (
                select s.job_id, s.first_seen, s.company_name, s.role_key, s.place_words
                  from public.job_search_index s
                 where s.live
                   and (%s)
                   and (%s)
                   and (%s)
                   and (%L::text is null or s.mode = %L)
                 order by s.first_seen desc nulls last
                 limit %s
                       ) newest
               ) hit
          join public.jobs j on j.job_id = hit.job_id
         where hit.copy = 1
           and public.listing_is_live(j)
           and (%L::text is null or lower(btrim(coalesce(j.location_mode::text, ''))) = %L)
         order by hit.first_seen desc nulls last
         limit %s
    $f$,
        v_titles,
        coalesce(v_cities, 'true'),
        coalesce(v_countries, 'true'),
        v_mode, v_mode,
        v_limit * 6,
        v_mode, v_mode,
        v_limit
    );

    return query execute v_sql;
end;
$$;

commit;

notify pgrst, 'reload schema';
