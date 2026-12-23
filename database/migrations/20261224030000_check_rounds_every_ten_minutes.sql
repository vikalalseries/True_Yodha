-- Small check rounds, often. Spec #81.
--
-- Hourly rounds asked Accenture dozens of questions at once and it began
-- refusing after eight. The same daily total in small rounds is what a board
-- will answer. `claim_listings_to_check` caps a company at eight a round.
--
-- Reverse: select cron.alter_job(jobid, schedule := '50 * * * *')
--            from cron.job where jobname = 'listing-check-round';

select cron.alter_job(jobid, schedule := '*/10 * * * *')
  from cron.job
 where jobname = 'listing-check-round';
