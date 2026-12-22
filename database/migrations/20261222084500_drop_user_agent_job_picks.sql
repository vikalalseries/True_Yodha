-- 20261222084500_drop_user_agent_job_picks.sql
-- Retire the frozen `user_agent_job_picks` snapshot table (approved by Shivam,
-- 2026-12-22).
--
-- Agent Picks are derived live from `user_job_matches` through the unified
-- Career-Ops recommendation seam (`app/services/matching/recommendations.py`,
-- shipped in 11004251 / 877bc37b). Zero code or SQL functions reference this
-- table, and `backend/tests/test_retired_remnants.py` guards against its
-- re-introduction.

DROP TABLE IF EXISTS public.user_agent_job_picks;

NOTIFY pgrst, 'reload schema';
