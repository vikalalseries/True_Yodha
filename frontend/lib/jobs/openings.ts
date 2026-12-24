import { formatCount } from "@/lib/format"

/** "456 openings", or nothing for a role with one (#82). Always "openings":
 *  a posting count is not how many people a company will hire. */
export function openingsLabel(count: number | null | undefined): string | null {
  return count != null && count > 1 ? `${formatCount(count)} openings` : null
}

/** Company page hero & SEO summary (#82 R5): "700 roles · 9,356 openings" when
 *  roles carry multiple openings, else "42 open roles" (never "42 roles · 42 openings"). */
export function companyRoleSummary(
  roleTotal: number | null | undefined,
  openingTotal: number | null | undefined,
): string {
  const openings = openingTotal ?? 0
  if (openings <= 0) return "No open roles"
  const roles = roleTotal ?? 0
  if (roles > 0 && openings > roles) {
    return `${formatCount(roles)} role${roles !== 1 ? "s" : ""} · ${formatCount(openings)} openings`
  }
  return `${formatCount(openings)} open role${openings !== 1 ? "s" : ""}`
}
