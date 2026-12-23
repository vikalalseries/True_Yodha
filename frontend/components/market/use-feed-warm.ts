"use client"

import { useCallback, useRef, useState } from "react"
import { useQuery, useQueryClient } from "@tanstack/react-query"
import type { JobFeedResponse } from "@/lib/api"
import type { FeedScope } from "@/lib/feed-scope"
import { useLaneYields } from "@/store/matchRunStore"
import { jobFeedQueryKey } from "./job-feed-query-key"

const POLL_MS = 15_000
const POLL_CAP = 120
/** Two minutes with no job read: the batch is stuck, so stop re-reading. */
const STALL_POLLS = 8

export interface WarmSnapshot {
  ranked: number
  reading: boolean
  read: number
  /** Re-reads in a row that found `read` unchanged. */
  stalled: number
}

export function warmPollInterval(polls: number, data: WarmSnapshot | undefined): number | false {
  if (polls >= POLL_CAP) return false
  if (!data) return POLL_MS
  if (data.stalled >= STALL_POLLS) return false
  if (!data.reading && data.ranked > 0) return false
  return POLL_MS
}

export function nextStalled(previous: WarmSnapshot | undefined, read: number): number {
  return previous && previous.read === read ? previous.stalled + 1 : 0
}

/**
 * Re-reads the `/market` feed while an explicit user-pulled `readMore`
 * ("Evaluate next roles", ADR-0027 amended) batch is draining on the Work Lane,
 * then stops automatically once `reading` finishes. Never auto-fires on mount.
 */
export function useFeedWarm({
  token,
  scope,
}: {
  token: string
  scope: FeedScope
}) {
  const qc = useQueryClient()
  const yieldLane = useLaneYields()
  const [acceptedFor, setAcceptedFor] = useState<string | null>(null)
  const [watching, setWatching] = useState(false)
  const polls = useRef(0)
  const last = useRef<WarmSnapshot | undefined>(undefined)
  const [watchRound, setWatchRound] = useState(0)

  const queryKey = jobFeedQueryKey({ token, scope })
  const signature = JSON.stringify(queryKey)

  useQuery({
    queryKey: ["feed-warm-watch", signature, watchRound],
    enabled: watching && !yieldLane,
    queryFn: async () => {
      polls.current += 1
      await qc.refetchQueries({ queryKey })
      const feed = qc.getQueryData<JobFeedResponse>(queryKey)
      const read = feed?.judgment?.read ?? 0
      last.current = {
        ranked: feed?.ranked_count ?? 0,
        reading: feed?.judgment?.reading ?? false,
        read,
        stalled: nextStalled(last.current, read),
      }
      return last.current
    },
    refetchInterval: (query) => warmPollInterval(polls.current, query.state.data),
  })

  const watch = useCallback(() => {
    polls.current = 0
    last.current = undefined
    setAcceptedFor(signature)
    setWatchRound((round) => round + 1)
    setWatching(true)
  }, [signature])

  return { accepted: acceptedFor === signature, watch }
}
