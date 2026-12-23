-- Is a public nickname taken? One yes/no, readable by a signed-in person
-- (DECISIONS OQ2, 2026-12-24).
--
-- A nickname is a public slug (/profile/{ninja_name}, SH1). Suggesting or
-- checking one needs to know whether ANY row holds it, which the caller's own
-- RLS cannot see, so the check read `user_profiles` with the service role. This
-- answers only that question, so the naming routes read nothing else of anyone.
--
-- Reversible: DROP FUNCTION public.ninja_name_taken(text);

CREATE OR REPLACE FUNCTION public.ninja_name_taken(p_name text)
RETURNS boolean
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path TO ''
AS $$
    SELECT EXISTS (SELECT 1 FROM public.user_profiles WHERE ninja_name = p_name);
$$;

REVOKE ALL ON FUNCTION public.ninja_name_taken(text) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.ninja_name_taken(text) TO authenticated, service_role;

NOTIFY pgrst, 'reload schema';
