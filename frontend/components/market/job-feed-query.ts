import { jobs } from "@/lib/api"
import type { FeedScope } from "@/lib/feed-scope"
import { jobFeedQueryKey } from "./job-feed-query-key"

/** The `/market` feed read. One definition, so the early read in `useEarlyFeed`
 *  and the list's own read are the same cache entry and one request. */
export function jobFeedQuery({ token, scope }: { token: string; scope: FeedScope }) {
  return {
    queryKey: jobFeedQueryKey({ token, scope }),
    queryFn: () => jobs.feed(token),
    staleTime: 30 * 60 * 1000,
    gcTime: 24 * 60 * 60 * 1000,
  }
}
