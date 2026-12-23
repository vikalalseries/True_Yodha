/**
 * Display helpers for playground company/role headings and skill chip labels.
 */

const CHIP_LOWER_WORDS = new Set(["and", "or", "of", "for", "to", "in", "with", "on", "at"])

/** Parser/import sentinel. Never a display name — empty string is the UI form. */
const COMPANY_SENTINEL = "Untitled company"

export function displayCompany(name: string | null | undefined): string {
  const t = name?.trim() ?? ""
  return !t || t === COMPANY_SENTINEL ? "" : t
}

export function resolvePlaygroundCompany(
  jobCompany: string | null | undefined,
  gapCompany: string | null | undefined,
): string {
  return displayCompany(jobCompany) || displayCompany(gapCompany)
}

/**
 * Nothing while the job loads. A job Myro has since delisted has no row to read,
 * but the saved application kept its title, so that names it; "Untitled role" is
 * only for a job with no title anywhere.
 */
export function resolvePlaygroundTitle(
  jobTitle: string | null | undefined,
  loading: boolean,
  savedTitle?: string | null,
): string {
  if (loading) return ""
  return jobTitle?.trim() || savedTitle?.trim() || "Untitled role"
}

export function formatKeywordChipLabel(label: string): string {
  return label
    .split(/\s+/)
    .map((word, index) => {
      if (index > 0 && CHIP_LOWER_WORDS.has(word.toLowerCase())) return word.toLowerCase()
      return word
    })
    .join(" ")
}
