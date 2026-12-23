"use client"

import { useQuery } from "@tanstack/react-query"
import { users } from "@/lib/api"
import { dataKeys } from "@/lib/domain-data"
import { useAuth } from "@/lib/hooks/use-auth"
import { useFeedScope } from "@/lib/hooks/use-feed-scope"
import { useLaneYields } from "@/store/matchRunStore"
import { jobFeedQuery } from "./job-feed-query"

/**
 * Starts the feed read beside the career-target gate instead of behind it. The
 * profile is needed first because the saved locations key the feed. Someone the
 * gate then asks for a target costs one unused read; confirming the target
 * invalidates `jobFeed`.
 */
export function useEarlyFeed() {
  const { token } = useAuth()
  const yieldLane = useLaneYields()
  const { data: profile } = useQuery({
    queryKey: dataKeys.profile(),
    queryFn: () => users.me(token!),
    enabled: !!token,
    staleTime: 5 * 60 * 1000,
  })
  const scope = useFeedScope(profile?.target_locations)
  useQuery({
    ...jobFeedQuery({ token: token ?? "", scope }),
    enabled: !!token && !!profile && !yieldLane,
  })
}
