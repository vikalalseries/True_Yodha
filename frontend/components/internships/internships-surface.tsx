"use client"

import Link from "next/link"
import { useQuery } from "@tanstack/react-query"
import { jobs } from "@/lib/api"
import { dataKeys } from "@/lib/domain-data"
import { FeedCard } from "@/components/jobs/feed-card"
import { feedDataFromFeedItem } from "@/lib/jobs/card-view"
import { applyLinkAttrs, cvForRolePath, resolveApplyTarget } from "@/lib/jobs/apply-transport"
import { useSession } from "@/lib/hooks/use-auth"
import { stashInternshipRoleReturn } from "@/lib/internship-role-return"
import "./internships.css"

export function InternshipsSurface() {
  // Passive read: /internships is public, and useAuth would bounce a logged-out
  // visitor to /login. Wait for session bootstrap (`ready`) so signed-in visitors
  // get their personalised #73 (2) ranking instead of caching an anonymous read.
  const { token, ready } = useSession()
  const { data, isLoading, isError } = useQuery({
    queryKey: dataKeys.internships("all"),
    queryFn: () => jobs.internships({ token: token ?? undefined }),
    enabled: ready,
    staleTime: 60_000,
  })
  const loading = !ready || isLoading
  const listings = data?.jobs ?? []

  return (
    <main className="intern-page">
      <p className="intern-kicker">Paid internships</p>
      <h1 className="intern-title">Internships</h1>
      <p className="intern-lead">
        Myro Supported openings apply here, and Myro tailors your CV for them free. The rest open the company portal.
      </p>
      <div className="intern-actions">
        <Link href="/market?lane=internships" style={{ display: "inline-flex", alignItems: "center", minHeight: 44, padding: "0 14px", border: "1px solid var(--tm-border-soft)", color: "var(--tm-text)", textDecoration: "none" }}>
          Open in Jobs
        </Link>
      </div>
      {loading ? <p className="intern-empty">Loading internships</p> : null}
      {isError ? <p className="intern-error">Could not load internships</p> : null}
      {!loading && listings.length === 0 ? (
        <p className="intern-empty">No live internships yet.</p>
      ) : (
        <div className="intern-list">
          {listings.map((job) => {
            const target = resolveApplyTarget({
              job_id: job.job_id,
              source_url: job.source_url,
              company: job.company_name,
              listing_venue: job.listing_venue,
            })
            const attrs = applyLinkAttrs(target)
            return (
              <FeedCard
                key={job.job_id}
                data={feedDataFromFeedItem(job, { hasCv: false })}
                variant="row"
                actions={target.kind === "hosted" ? (
                  <span className="intern-actions" style={{ margin: 0 }}>
                    <a
                      href={cvForRolePath(job.job_id)}
                      className="intern-submit"
                      style={{ display: "inline-flex", alignItems: "center", padding: "0 14px", textDecoration: "none" }}
                      onClick={() => {
                        if (!token) stashInternshipRoleReturn({ kind: "cv", jobId: job.job_id })
                      }}
                    >
                      CV for this role
                    </a>
                    {attrs.href ? (
                      <a
                        {...attrs}
                        className="intern-secondary"
                        onClick={() => {
                          if (!token) stashInternshipRoleReturn({ kind: "apply", jobId: job.job_id })
                        }}
                      >
                        {target.actionLabel}
                      </a>
                    ) : null}
                  </span>
                ) : attrs.href && target.actionLabel ? (
                  <a
                    {...attrs}
                    className="intern-submit"
                    style={{
                      display: "inline-flex",
                      alignItems: "center",
                      padding: "0 14px",
                      textDecoration: "none",
                      background: "transparent",
                      color: "var(--tm-text)",
                      borderColor: "var(--tm-border-soft)",
                    }}
                  >
                    {target.actionLabel}{target.kind === "direct" ? " ↗" : ""}
                  </a>
                ) : null}
              />
            )
          })}
        </div>
      )}
    </main>
  )
}
