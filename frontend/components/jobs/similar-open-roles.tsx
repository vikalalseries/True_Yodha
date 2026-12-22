"use client"

/**
 * Open roles like a gone one, under the band that says it is gone.
 *
 * Shivam, 2026-12-23: wherever a person went to apply and came back to find the
 * role gone, Myro says so and hands them the roles like it that are still open.
 * The server picks them (`GET /jobs/{id}/similar-open`: their own list first,
 * then the freshest in the same family); this only shows them. Every Apply
 * surface renders it through `ApplyCapturePrompt`, so no surface wires its own.
 */

import Link from "next/link"
import { useQuery } from "@tanstack/react-query"

import { jobs } from "@/lib/api"
import { similarRolesHref } from "@/lib/jobs/similar-roles"

export function SimilarOpenRoles({ token, jobId }: { token: string; jobId: string }) {
  const similar = useQuery({
    queryKey: ["similarOpen", jobId],
    queryFn: () => jobs.similarOpen(token, jobId),
    staleTime: 10 * 60 * 1000,
    retry: false,
  })

  if (similar.isLoading) {
    return <p className="text-[var(--tm-text-muted)]">Finding roles like it</p>
  }
  const roles = similar.data?.roles ?? []
  const more = similarRolesHref(similar.data?.cluster)

  return (
    <div className="flex w-full flex-col gap-2">
      {roles.length > 0 ? (
        <ul className="flex flex-col gap-1.5" aria-label="Open roles like it">
          {roles.map((role) => (
            <li key={role.job_id}>
              <Link
                href={`/market?jobId=${encodeURIComponent(role.job_id)}`}
                className="tm-link tm-control-focus block rounded-sm"
              >
                {role.job_title}
              </Link>
              <span className="text-[var(--tm-text-muted)]">
                {[role.company_name, role.location].filter(Boolean).join(" · ")}
              </span>
            </li>
          ))}
        </ul>
      ) : null}
      <Link href={more} className="tm-link tm-control-focus self-start rounded-sm">
        {roles.length > 0 ? "More like it" : "Open roles like it"}
      </Link>
    </div>
  )
}
