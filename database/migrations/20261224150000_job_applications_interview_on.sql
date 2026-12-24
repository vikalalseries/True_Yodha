-- W1: Interview date on job_applications (specs/ARCHITECTURE_ONE_MAIN_BUTTON.md §8 W1)
alter table public.job_applications
  add column if not exists interview_on date default null;
