/**
 * A signed-out visitor coming from LinkedIn Services (/apply-pack) comes right
 * back to /apply-pack after signing up or signing in, so they can buy the
 * 3-month CV support pack and submit their CV rewrite brief without getting
 * detoured onto /onboarding or /market.
 *
 * sessionStorage survives the OAuth full-page redirect. postAuthDestination
 * reads `hasApplyPackReturn`. There is still no caller-supplied URL.
 */
const RETURN_KEY = "myro_apply_pack_return_v1"

export function stashApplyPackReturn(): void {
  try {
    sessionStorage.setItem(RETURN_KEY, "1")
  } catch {
    // Without storage, sign-in lands on the default destination.
  }
}

export function hasApplyPackReturn(): boolean {
  try {
    return sessionStorage.getItem(RETURN_KEY) === "1"
  } catch {
    return false
  }
}

/** They are back on /apply-pack; the return has done its job. */
export function clearApplyPackReturn(): void {
  try {
    sessionStorage.removeItem(RETURN_KEY)
  } catch {
    // nothing to clear
  }
}
