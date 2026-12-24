"use client"

import * as React from "react"
import { useQuery } from "@tanstack/react-query"
import { Button } from "@/components/ui/button"
import { Skeleton } from "@/components/ui/skeleton"
import { jobs } from "@/lib/api"
import { dataKeys } from "@/lib/domain-data"
import { formatCount } from "@/lib/format"
import { openingsLabel } from "@/lib/jobs/openings"

/** Two rows on a phone. A bank teller is open in hundreds of places. */
const FIRST_SHOWN = 6

/**
 * Which city's opening this is (#82). A card stands for a role; the person saves,
 * tailors for and applies to one opening of it. The server orders the places:
 * theirs first, then where most are open. Picking one changes the page to that
 * opening, and nothing else on it moves.
 */
export function OpeningChoice({ token, jobId, openings, chosenId, onChoose }: {
  token: string
  /** The card's own job: the places stay put while the choice moves. */
  jobId: string
  /** The card's count, which says whether there is anything to wait for. */
  openings: number | null | undefined
  chosenId: string
  onChoose: (jobId: string) => void
}) {
  const [all, setAll] = React.useState(false)
  const count = openingsLabel(openings)
  const query = useQuery({
    queryKey: dataKeys.roleOpenings(jobId),
    queryFn: () => jobs.openings(token, jobId),
    enabled: !!token && count != null,
    staleTime: 10 * 60 * 1000,
    retry: false,
  })
  if (count == null) return null
  if (query.isLoading) return <Skeleton style={{ width: "72%", height: 32, borderRadius: 8 }} />

  const places = query.data ?? []
  if (places.length < 2) {
    // Nothing to pick. The page's count is of now; the card's is of the last rebuild.
    const now = query.data ? openingsLabel(places[0]?.openings) : count
    return now ? <p className="text-[length:var(--tm-fs-body)] text-[var(--tm-text-muted)]">{now}</p> : null
  }

  // A place past the first few stays in sight once it is the one chosen.
  const shown = all ? places : places.filter((p, i) => i < FIRST_SHOWN || p.job_id === chosenId)
  return (
    <div role="group" aria-label="Openings by city" className="flex max-h-[40dvh] flex-wrap gap-2 overflow-y-auto">
      {shown.map((place) => (
        <Button
          key={place.job_id}
          variant="ghost"
          size="sm"
          className="border-[var(--tm-border-soft)]"
          aria-pressed={place.job_id === chosenId}
          onClick={() => onChoose(place.job_id)}
        >
          {place.place}
          {place.openings > 1 ? (
            <span className="tabular-nums text-[var(--tm-text-muted)]" aria-label={`${place.openings} openings`}>
              {formatCount(place.openings)}
            </span>
          ) : null}
        </Button>
      ))}
      {shown.length < places.length ? (
        <Button variant="ghost" size="sm" onClick={() => setAll(true)}>
          {formatCount(places.length - shown.length)} more
        </Button>
      ) : null}
    </div>
  )
}
