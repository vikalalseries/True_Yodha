-- What the server computes, a person can read and not write (DECISIONS OQ2, 2026-12-24).
--
-- Each of these tables had a FOR ALL "own rows" policy (user_piles: an own
-- DELETE), and `authenticated` holds table-wide INSERT/UPDATE/DELETE. With the
-- public anon key a signed-in person could write their own Myro Score, score
-- history, skills, job matches and verdicts, persona, merge verdicts, or drop
-- their cached piles. Their values are the server's: the score is computed,
-- skills come from the CV read, matches from the judge.
--
-- Every write to them now goes through the service role (`server_writer` in
-- app/database.py, `JobsRepository._admin_db`), so this ships AFTER that code
-- is live. Reads stay own-row under RLS.
--
-- Left writable on purpose, as the person's own input: career_profile, roles,
-- stories and CV points (their career, edited and validated through the API),
-- cv_versions and master revisions (their CV), job_applications (their tracker;
-- the employer's answer is guarded by 20261224110000), milestones and skill
-- targets, job_tracks, learning_path_requests, preflight_orders, reach_targets,
-- user_connections, user_dismissed_job_cards, direction_title_filters,
-- user_memory, user_feedback, job_feedback_events, job_apply_intents,
-- cv_dump_entries, cv_application_attempts, application_reviews, and the
-- read/archived state of user_notifications. user_profiles is guarded by
-- 20261224090000.
--
-- Reversible: recreate the dropped policies from the names below as FOR ALL
-- with the same own-row qual, and GRANT INSERT, UPDATE, DELETE back.

DROP POLICY IF EXISTS "own scores" ON public.mirror_scores;
DROP POLICY IF EXISTS "own score history" ON public.mirror_score_history;
DROP POLICY IF EXISTS "own skills" ON public.user_skills;
DROP POLICY IF EXISTS "own matches" ON public.user_job_matches;
DROP POLICY IF EXISTS role_merge_verdicts_own ON public.role_merge_verdicts;
DROP POLICY IF EXISTS story_merge_verdicts_own ON public.story_merge_verdicts;
DROP POLICY IF EXISTS "own persona" ON public.user_persona;
DROP POLICY IF EXISTS user_piles_delete_own ON public.user_piles;

CREATE POLICY mirror_scores_select_own ON public.mirror_scores
    FOR SELECT TO authenticated USING ((SELECT auth.uid()) = user_id);
CREATE POLICY mirror_score_history_select_own ON public.mirror_score_history
    FOR SELECT TO authenticated USING ((SELECT auth.uid()) = user_id);
CREATE POLICY user_skills_select_own ON public.user_skills
    FOR SELECT TO authenticated USING ((SELECT auth.uid()) = user_id);
CREATE POLICY user_job_matches_select_own ON public.user_job_matches
    FOR SELECT TO authenticated USING ((SELECT auth.uid()) = user_id);
CREATE POLICY role_merge_verdicts_select_own ON public.role_merge_verdicts
    FOR SELECT TO authenticated USING ((SELECT auth.uid()) = user_id);
CREATE POLICY story_merge_verdicts_select_own ON public.story_merge_verdicts
    FOR SELECT TO authenticated USING ((SELECT auth.uid()) = user_id);
CREATE POLICY user_persona_select_own ON public.user_persona
    FOR SELECT TO authenticated USING ((SELECT auth.uid()) = user_id);

REVOKE INSERT, UPDATE, DELETE ON
    public.mirror_scores, public.mirror_score_history, public.user_skills,
    public.user_job_matches, public.user_piles, public.role_merge_verdicts,
    public.story_merge_verdicts, public.user_persona
FROM authenticated, anon;

-- The fold and its undo write story_merge_verdicts; the server calls them.
REVOKE EXECUTE ON FUNCTION public.story_identity_fold(uuid, uuid, uuid, text, text, uuid[], uuid[], jsonb, text[], uuid[], jsonb)
    FROM PUBLIC, authenticated, anon;
REVOKE EXECUTE ON FUNCTION public.story_identity_unfold(uuid, uuid, uuid, uuid[], uuid[], uuid[], jsonb, text[], uuid[])
    FROM PUBLIC, authenticated, anon;

NOTIFY pgrst, 'reload schema';
