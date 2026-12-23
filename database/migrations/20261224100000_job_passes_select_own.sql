-- A person can read their own job passes (DECISIONS OQ2, 2026-12-24).
--
-- `job_passes` is what a person bought: RLS was on with no policy, so only the
-- service role could read it. Coin history now reads a person's ledger with
-- their own token, and names each pass from this table. Read only: passes are
-- still written by the server when a charge settles.
--
-- Reversible: DROP POLICY job_passes_select_own ON public.job_passes;

DROP POLICY IF EXISTS job_passes_select_own ON public.job_passes;
CREATE POLICY job_passes_select_own ON public.job_passes
    FOR SELECT TO authenticated
    USING ((SELECT auth.uid()) = user_id);
