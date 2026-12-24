import type { ReactNode } from "react"
import type { CareerBand } from "@/lib/api"
import type { UseFollowCompany } from "@/lib/hooks/use-follow-company"
import type { FeedFilters } from "./feed-types"

export interface MarketJobsTabProps {
  token: string
  hasCv: boolean
  targetRoles: string[]
  chipCountMap: Record<string, number>
  selectedCluster: string | null
  onSelectCluster: (cluster: string | null) => void
  initialFilters?: FeedFilters
  initialQuery?: string
  onFiltersChange?: (filters: FeedFilters) => void
  onQueryChange?: (query: string) => void
  /** Search, skill and filters as ONE URL write, for a single tap that sets
   *  more than one (a followed company in the rail sets the filter and the box). */
  onBrowse?: (patch: { q?: string; skill?: string | null; filters?: FeedFilters }) => void
  initialSkillFacet?: string | null
  onSkillFacetChange?: (skill: string | null) => void
  exploredCareerBands?: CareerBand[]
  onExploredCareerBandsChange?: (bands: CareerBand[]) => void
  targetLocations: string[]
  followCompany: Pick<UseFollowCompany, "followedNames" | "action">
  analyticsEnabled?: boolean
  demandEnabled?: boolean
  hostedEnabled?: boolean
  onFeedSettled?: () => void
  onDemandSettled?: () => void
  onAnalyticsSettled?: () => void
  /** Above the Picked for you feed only (Myro Search strip, tailor coach). */
  header?: ReactNode
  /** The left rail: you. */
  you: ReactNode
  /** Picked for you · Saved · Tailored · Applied, over every tab. */
  ribbon: ReactNode
  /** Saved, Tailored or Applied in place of the feed; absent on Picked for you. */
  body?: ReactNode
  /** A job the address names, to open over the feed. */
  linkedJobId?: string | null
  onLinkedJobClosed?: () => void
}
