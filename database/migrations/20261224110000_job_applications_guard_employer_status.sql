-- An applicant cannot write the employer's answer (DECISIONS OQ2, 2026-12-24).
--
-- `job_applications.employer_status` is what the employer of a Myro-hosted
-- internship decided about an applicant (`hosted_applicants.decide`, service
-- role, after checking the post is theirs). The "own applications" policy is
-- FOR ALL, so an applicant could PATCH their own row to "shortlisted" with the
-- public anon key, and the employer's list would show it. The rest of the row
-- is the person's own tracker and stays theirs to edit.
--
-- A write made as `authenticated` or `anon` keeps the stored employer answer;
-- an insert made that way starts without one.
--
-- Reversible: DROP TRIGGER job_applications_guard ON public.job_applications;
--             DROP FUNCTION private.job_applications_guard();

CREATE OR REPLACE FUNCTION private.job_applications_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path TO ''
AS $$
BEGIN
    IF current_user NOT IN ('authenticated', 'anon') THEN
        RETURN NEW;
    END IF;
    IF TG_OP = 'INSERT' THEN
        NEW.employer_status := NULL;
        NEW.employer_status_at := NULL;
        RETURN NEW;
    END IF;
    NEW.employer_status := OLD.employer_status;
    NEW.employer_status_at := OLD.employer_status_at;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS job_applications_guard ON public.job_applications;
CREATE TRIGGER job_applications_guard
    BEFORE INSERT OR UPDATE ON public.job_applications
    FOR EACH ROW EXECUTE FUNCTION private.job_applications_guard();
