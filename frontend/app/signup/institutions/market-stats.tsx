"use client"

import { useQuery } from "@tanstack/react-query"
import { publicStats, type PublicStatsResponse } from "@/lib/api"
import { formatCount } from "@/lib/format"

/** The corpus counts, or nothing: a number we have not read is never drawn. */
export function MarketStatsCard({ stats }: { stats: PublicStatsResponse | null }) {
  if (!stats?.jobs_tracked || !stats.companies_monitored || !stats.total_industries) return null

  const figures = [
    { label: "Jobs tracked", value: stats.jobs_tracked },
    { label: "Companies", value: stats.companies_monitored },
    { label: "Industries", value: stats.total_industries },
  ]
  return (
    <div className="es-intel-card">
      <div className="es-intel-head">
        <div className="es-intel-head-label">
          <span className="es-live-dot" aria-hidden="true" /> What&apos;s hiring right now
        </div>
        <div className="es-intel-head-ts">
          UPDATED {new Date(stats.as_of).toISOString().slice(11, 16)} UTC
        </div>
      </div>
      <div className="es-intel-stats">
        {figures.map((figure) => (
          <div className="es-stat" key={figure.label}>
            <div className="es-stat-num">{formatCount(figure.value)}</div>
            <div className="es-stat-label">{figure.label}</div>
          </div>
        ))}
      </div>
    </div>
  )
}

export function MarketStats() {
  const query = useQuery({
    queryKey: ["landing", "public-stats"],
    queryFn: () => publicStats.get(),
    staleTime: 60 * 60 * 1000,
    refetchOnWindowFocus: false,
    retry: 1,
  })
  return <MarketStatsCard stats={query.data ?? null} />
}
