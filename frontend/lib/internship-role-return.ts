/**
 * Carried-intent return for a signed-out visitor who clicked "Apply here" or
 * "CV for this role" on an internship listing (Shivam, 2026-12-21).
 *
 * Mirrors `apply-pack-return.ts` and `internship-post-stash.ts`:
 * sessionStorage survives the OAuth full-page redirect, `postAuthDestination`
 * reads `readInternshipRoleReturn()`, and there is still no arbitrary
 * caller-supplied URL — only a validated `jobId` and one of two known shapes.
 */
const RETURN_KEY = "myro_internship_role_return_v1"
const SAFE_JOB_ID_RE = /^[A-Za-z0-9._:-]{1,128}$/

export interface InternshipRoleReturn {
  kind: "apply" | "cv"
  jobId: string
}

function isValidJobId(value: unknown): value is string {
  return typeof value === "string" && SAFE_JOB_ID_RE.test(value)
}

export function internshipRoleReturnPath(intent: InternshipRoleReturn): string {
  const id = encodeURIComponent(intent.jobId)
  return intent.kind === "cv" ? `/cv?jobId=${id}` : `/internships/${id}/apply`
}

export function stashInternshipRoleReturn(intent: InternshipRoleReturn): void {
  if (!isValidJobId(intent.jobId)) return
  try {
    sessionStorage.setItem(RETURN_KEY, JSON.stringify({ kind: intent.kind, jobId: intent.jobId }))
  } catch {
    // Without storage, sign-in lands on the default destination.
  }
}

/** Read without clearing — used by postAuthDestination to pick the landing. */
export function readInternshipRoleReturn(): InternshipRoleReturn | null {
  let raw: string | null = null
  try {
    raw = sessionStorage.getItem(RETURN_KEY)
  } catch {
    return null
  }
  if (!raw) return null
  try {
    const parsed = JSON.parse(raw) as { kind?: unknown; jobId?: unknown }
    if ((parsed.kind === "apply" || parsed.kind === "cv") && isValidJobId(parsed.jobId)) {
      return { kind: parsed.kind, jobId: parsed.jobId }
    }
    return null
  } catch {
    return null
  }
}

/** They are back on the role; the return has done its job. */
export function clearInternshipRoleReturn(): void {
  try {
    sessionStorage.removeItem(RETURN_KEY)
  } catch {
    // nothing to clear
  }
}
