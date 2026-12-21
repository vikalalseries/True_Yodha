import { hasApplyPackReturn } from "@/lib/apply-pack-return"
import {
  internshipRoleReturnPath,
  readInternshipRoleReturn,
  type InternshipRoleReturn,
} from "@/lib/internship-role-return"

interface PostAuthDestinationInput {
  firstSignup: boolean
  hasPendingAnonCv: boolean
  /** The anon user clicked Save on a job card before auth (Exception 2). */
  hasPendingJobSave: boolean
  /**
   * A recruiter is coming back to her door: she wrote a post and pressed Post
   * before she had an account, or she signed in from the door to see who
   * applied. She lands on /recruiters — never the CV upload stepper, which
   * asked a recruiter for her own CV, and never Jobs.
   */
  recruiterReturning: boolean
  /**
   * They asked to delete the account while signed out (/terms#delete-account).
   * Sign-in brings them back to that section, not to Jobs. Play requires the
   * deletion URL to work from the web.
   */
  accountDeletionReturn: boolean
  /**
   * They arrived on /apply-pack while signed out (e.g. from LinkedIn Services
   * CV writing requests) and clicked Sign up / Sign in to buy and start their
   * 3-month CV support. Return them right to /apply-pack.
   */
  applyPackReturn?: boolean
  /**
   * A signed-out visitor clicked "Apply here" or "CV for this role" on an
   * internship listing. Return them straight to that role after sign-in.
   */
  internshipRoleReturn?: InternshipRoleReturn | null
  /**
   * The Chrome extension opened the connect handshake while logged out
   * (Exception 0). Already validated against EXTENSION_REDIRECT_RE by the
   * stash; null when absent.
   */
  pendingExtensionConnect: string | null
  /**
   * This sign-in is finishing a partner consent (the connect screen's Google
   * button, or the link the person asked to be emailed). The account usually
   * already exists. Landing is still /onboarding: that page sends a finished
   * journey on to /market and leaves a person with no CV on the upload.
   * A direct partner sign-in does not set this — it has no `link_partner`.
   */
  completingPartnerLink: boolean
}

/**
 * Where a user lands after auth, keyed on CARRIED INTENT — never on a URL the
 * caller asked for. There is deliberately no deep-link return (Shivam,
 * 2026-07-11): login always ends on a known surface, so there is zero "why am I
 * here?" surprise. A shared or emailed link to an authed page routes to /market.
 *
 * The old `next` input existed to support that return and was ignored for its
 * whole life, while 27 lines of plumbing across the gate store, the modal and
 * both auth forms kept threading it — teaching every reader that deep-link
 * return worked. Deleted 2026-07-31. If it is ever wanted, add it here first and
 * thread it afterwards; a dead parameter is worse than a missing one.
 */
export function postAuthDestination({
  firstSignup,
  hasPendingAnonCv,
  hasPendingJobSave,
  recruiterReturning,
  accountDeletionReturn,
  applyPackReturn = hasApplyPackReturn(),
  internshipRoleReturn = readInternshipRoleReturn(),
  pendingExtensionConnect,
  completingPartnerLink,
}: PostAuthDestinationInput): string {
  // Exception 0: the extension is mid-handshake and blocked on a session. It
  // outranks the others because it is the only intent the user cannot resume by
  // navigating — the redirect_uri came from launchWebAuthFlow and is gone once
  // this tab moves on. A stashed CV or job save is still there afterwards.
  if (pendingExtensionConnect) {
    return `/extension/connect?redirect_uri=${encodeURIComponent(pendingExtensionConnect)}`
  }
  // Exception 1: a CV dropped on the marketing page before login → claim + score it.
  if (hasPendingAnonCv) return "/cv?upload=1"
  // Exception 2: a job saved from a job card → the replay saves it; land on the
  // saved worklist so it's the first thing they see. Carried intent overrides
  // onboarding, exactly as the anon-CV claim does.
  if (hasPendingJobSave) return "/collections"
  // Exception 3: a recruiter coming back to her door (lib/internship-post-stash).
  if (recruiterReturning) return "/recruiters"
  // They asked to delete the account. This beats the daily surface and a
  // brand-new signup, and loses to work already in flight (the extension
  // handshake, a dropped CV, a saved job).
  if (accountDeletionReturn) return "/terms#delete-account"
  // Cold visitor coming from /apply-pack (LinkedIn Services CV writing door).
  if (applyPackReturn) return "/apply-pack"
  // Signed-out visitor who clicked Apply or CV for this role on an internship.
  if (internshipRoleReturn) return internshipRoleReturnPath(internshipRoleReturn)
  // Partner consent just closed. The account often already exists and has
  // never uploaded; /onboarding is the one rule that keeps them on the upload
  // and sends a finished journey on to /market. Checked before firstSignup
  // only so the two reasons to enter the funnel stay named.
  if (completingPartnerLink) return "/onboarding"
  // Brand-new signup runs the first-run onboarding stepper.
  if (firstSignup) return "/onboarding"
  // Everyone else: the daily surface, always.
  return "/market"
}
