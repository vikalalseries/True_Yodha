-- The scan says which role each job is, so the pile can keep one card per role
-- after it has applied the person's cities. Spec #82, step R2.
--
-- `p_companies` and `p_per_company` go: they served a second scan, over followed
-- companies only, whose rows the full scan already holds. The pile now takes the
-- ten from there, after the city check, so ten postings of one role in ten cities
-- no longer use up a followed company's places.
--
-- Applied AFTER the code that stopped passing them is live. That code reads a scan
-- without `role_key` as "role unknown" and merges nothing.
--
-- Reverse: `title_scan` from 20261224180000.

begin;

set local lock_timeout = '5s';

drop function if exists public.title_scan(text[], text[], text[], text[], numeric, numeric, text[], integer, text[]);

create or replace function public.title_scan(
    p_positive text[],
    p_negative text[] default null,
    p_boost text[] default null,
    p_countries text[] default null,
    p_year_hi numeric default null,
    p_centre numeric default null,
    p_prefer text[] default null
)
returns table(
    job_id text,
    company_name text,
    role_key text,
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
           once.role_key,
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
  )
  select scored.id,
         scored.company_name,
         scored.role_key,
         scored.t_score,
         scored.t_hits,
         scored.is_boosted,
         scored.has_jd,
         scored.last_verified_live_at
    from scored
   where exists (
       select 1
         from public.jobs j
        where j.job_id = scored.id
          and public.listing_is_live(j)
     )
   order by scored.t_score desc, scored.is_boosted desc, scored.has_jd desc,
            scored.last_verified_live_at desc nulls last, scored.id;
end;
$$;

revoke all on function public.title_scan(text[], text[], text[], text[], numeric, numeric, text[]) from public, anon, authenticated;
grant execute on function public.title_scan(text[], text[], text[], text[], numeric, numeric, text[]) to service_role;

commit;

notify pgrst, 'reload schema';
