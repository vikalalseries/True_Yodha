import { formatCount } from "@/lib/format"

/** "456 openings", or nothing for a role with one (#82). Always "openings":
 *  a posting count is not how many people a company will hire. */
export function openingsLabel(count: number | null | undefined): string | null {
  return count != null && count > 1 ? `${formatCount(count)} openings` : null
}
