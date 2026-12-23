-- One writer for jobs.career_band once Stage A has stamped a role (2026-12-23).
--
-- 20261213170000 made Stage A stamp `role_function` and its canonical
-- `career_band` in one write, and reconciled 1,417 stamped rows. The drift came
-- back: 1,784 live jobs disagreed on 2026-12-23 (`disagreement:career_band` and
-- `disagreement:career_band_unstored`, 17 days open). The scraper keeps its own
-- band classifier and sends `career_band` (its guess, or '' when unsure) on every
-- upsert, after Stage A has stamped the row. Two writers, one column.
--
-- The rule now lives where both writers meet: when a row has a role function the
-- band IS that function's band. A row Stage A has not reached keeps whatever the
-- scraper sent. The 1,792 rows the scraper overwrote are put back in the same
-- statement, as 20261213170000 did.
--
-- Reversible: DROP TRIGGER canonical_career_band ON public.jobs;
--             DROP FUNCTION private.canonical_career_band();

CREATE OR REPLACE FUNCTION private.canonical_career_band()
RETURNS trigger
LANGUAGE plpgsql
SET search_path TO ''
AS $$
DECLARE
    v_band text;
BEGIN
    v_band := public.career_band_for_role_function(NEW.role_function);
    IF v_band IS NOT NULL THEN
        NEW.career_band := v_band;
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS canonical_career_band ON public.jobs;
CREATE TRIGGER canonical_career_band
    BEFORE INSERT OR UPDATE OF career_band, role_function ON public.jobs
    FOR EACH ROW EXECUTE FUNCTION private.canonical_career_band();

UPDATE public.jobs AS j
SET career_band = public.career_band_for_role_function(j.role_function)
WHERE j.role_function IS NOT NULL
  AND public.career_band_for_role_function(j.role_function) IS NOT NULL
  AND j.career_band IS DISTINCT FROM public.career_band_for_role_function(j.role_function);

NOTIFY pgrst, 'reload schema';
