-- W2: Weekly application goal on user_profiles (specs/ARCHITECTURE_ONE_MAIN_BUTTON.md §8 W2)
-- Additive, reversible: ALTER TABLE public.user_profiles DROP COLUMN IF EXISTS weekly_goal;
alter table public.user_profiles
  add column if not exists weekly_goal smallint default null
  check (weekly_goal is null or (weekly_goal >= 1 and weekly_goal <= 20));
