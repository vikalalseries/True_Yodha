-- The scan, whole. Spec #82, after R2.
--
-- The API returns at most 1,000 rows of any function, whatever the function finds.
-- 7 of the 16 piles on 2026-12-25 were cut there, before the person's cities were
-- applied, so a job in their own city ranked 1,001st was never considered. Since
-- R2 takes followed companies from this scan too, the cut reached those as well.
--
-- One value is one row, and is not cut. The pile keeps its best 1,000 itself, after
-- the cities (`pile.PILE_LIMIT`).
--
-- Reverse: drop function public.title_scan_rows(text[], text[], text[], text[],
-- numeric, numeric, text[]);

create or replace function public.title_scan_rows(
    p_positive text[],
    p_negative text[] default null,
    p_boost text[] default null,
    p_countries text[] default null,
    p_year_hi numeric default null,
    p_centre numeric default null,
    p_prefer text[] default null
)
returns json
language sql
stable
security definer
set search_path = ''
as $$
  select coalesce(json_agg(hit), '[]'::json)
    from public.title_scan(p_positive, p_negative, p_boost, p_countries, p_year_hi, p_centre, p_prefer) hit
$$;

revoke all on function public.title_scan_rows(text[], text[], text[], text[], numeric, numeric, text[]) from public, anon, authenticated;
grant execute on function public.title_scan_rows(text[], text[], text[], text[], numeric, numeric, text[]) to service_role;

notify pgrst, 'reload schema';
