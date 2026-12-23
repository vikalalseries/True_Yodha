"use client"

import { useMemo } from "react"
import { useQuery } from "@tanstack/react-query"
import { users, type UserProfile } from "@/lib/api"
import { dataKeys } from "@/lib/domain-data"
import { useAuth } from "@/lib/hooks/use-auth"
import { useFeedScope } from "@/lib/hooks/use-feed-scope"
import { readIdentitySnapshot } from "@/lib/identity-cache"
import { agentPicksQuery } from "@/lib/jobs/job-triage-cache"
import { useLaneYields } from "@/store/matchRunStore"
import { jobFeedQuery } from "./job-feed-query"

/**
 * Starts the `/market` J0 reads (Agent Picks + Jobs feed) immediately beside
 * the career-target gate instead of behind it.
 *
 * - Agent Picks (which renders the first card & LCP `<h3 class="fc-role">`)
 *   depends only on `token`, so it starts immediately without waiting on
 *   `/users/me` or `/career-skill-path`.
 * - The Jobs feed keys on saved `target_locations`; seeding from the in-memory
 *   identity snapshot starts it at 0ms on return visits and right after
 *   `/users/me` on cold loads.
 */
export function useEarlyFeed() {
  const { token } = useAuth()
  const yieldLane = useLaneYields()
  const profileSnapshot = useMemo(
    () => readIdentitySnapshot<UserProfile>("profile", token),
    [token],
  )
  const { data: profile } = useQuery({
    queryKey: dataKeys.profile(),
    queryFn: () => users.me(token!),
    enabled: !!token,
    staleTime: 5 * 60 * 1000,
    initialData: profileSnapshot?.data,
    initialDataUpdatedAt: profileSnapshot?.ts,
  })
  useQuery({
    ...agentPicksQuery(token ?? ""),
    enabled: !!token && !yieldLane,
  })
  const scope = useFeedScope(profile?.target_locations)
  useQuery({
    ...jobFeedQuery({ token: token ?? "", scope }),
    enabled: !!token && !!profile && !yieldLane,
  })
}
