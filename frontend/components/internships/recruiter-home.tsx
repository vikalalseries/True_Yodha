"use client"

import Link from "next/link"
import { useQuery } from "@tanstack/react-query"
import { jobs, type HostedPost } from "@/lib/api"
import { FeedCard } from "@/components/jobs/feed-card"
import { Button } from "@/components/ui/button"
import { feedDataFromFeedItem } from "@/lib/jobs/card-view"
import { formatDate } from "@/lib/format"
import { EMPLOYER_STATUS_WORD } from "@/lib/jobs/employer-status"
import { ReachCount } from "./reach-count"
import { applicantsKey } from "./keys"
import "./internships.css"

const STATE_LABEL: Record<NonNullable<HostedPost["hosted_review"]>, string> = {
  pending: "In review",
  cleared: "Live",
  refused: "Not cleared",
}

function Applicants({ token, post }: { token: string; post: HostedPost }) {
  const { data } = useQuery({
    queryKey: applicantsKey(post.job_id),
    queryFn: () => jobs.internshipApplicants(token, post.job_id),
    enabled: post.applicant_count > 0,
    staleTime: 30_000,
  })
  if (post.applicant_count === 0) return <p className="intern-empty">No applicants yet</p>
  return (
    <ul className="intern-applicants">
      {(data?.applicants ?? []).map((a) => (
        <li key={a.application_id}>
          <Link href={`/recruiters/${encodeURIComponent(post.job_id)}/applicants/${a.application_id}`}>
            <span className="intern-applicant-name">{a.name}</span>
            <span className="intern-applicant-meta">
              {formatDate(a.applied_at, "short")}
              {a.employer_status ? ` · ${EMPLOYER_STATUS_WORD[a.employer_status]}` : ""}
            </span>
          </Link>
        </li>
      ))}
    </ul>
  )
}

/** Her openings: the state, who it reaches, the card as seekers see it, who applied. */
export function RecruiterHome({
  token, posts, onPostAnother,
}: {
  token: string
  posts: HostedPost[]
  onPostAnother: () => void
}) {
  return (
    <main className="intern-page">
      <div className="intern-actions">
        <Button type="button" variant="neutral" size="lg" onClick={onPostAnother}>Post another opening</Button>
      </div>
      {posts.map((post) => {
        const state = post.hosted_review ?? "cleared"
        return (
          <section key={post.job_id} className="intern-post">
            <p className="intern-kicker">{STATE_LABEL[state]}</p>
            <h1 className="intern-title">{post.job_title}</h1>
            {state === "pending" ? (
              <p className="intern-lead">
                Seekers see this under Myro Supported once Myro checks it, within a day. We email you when it is live. Each application is their CV, Myro Score and skills.
              </p>
            ) : null}
            <ReachCount
              input={{
                city: post.location ?? "",
                remote: post.location_mode === "remote",
                skills: post.skills ?? [],
                kind: post.employment_kind === "full_time" ? "full_time" : "internship",
                minYears: post.min_years_experience ?? null,
              }}
            />
            {/* The listing as a seeker sees it, minus the per-viewer fit slot:
                without a CV that slot asks the viewer to upload one. */}
            <FeedCard data={{ ...feedDataFromFeedItem(post, { hasCv: false }), fit: null }} variant="row" />
            {state === "cleared" ? (
              <>
                <h2 className="intern-subtitle">
                  Applicants{post.applicant_count > 0 ? ` · ${post.applicant_count}` : ""}
                </h2>
                <Applicants token={token} post={post} />
              </>
            ) : null}
          </section>
        )
      })}
    </main>
  )
}
