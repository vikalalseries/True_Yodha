/**
 * usePlaygroundModel — the CV Playground v2 read model.
 *
 * Turns (job, JD coverage, live CV, hidden set) into what the v2 surface renders:
 * the asks this CV proves (MATCH1), the requirement count for the header, the coverage gap
 * requirements for the intake seed, the content-quality fix list, and the sheet
 * metadata. Pure reads — mutations stay in the view.
 *
 * Taxonomy is banned here (2026-07-18): the job's requirements, the score, and
 * the JD-fix work ALL come from jd_coverage (the JD's REAL requirements, parsed
 * by a judgment-lane model and matched against the user's stories + CV lines) —
 * never job_skills. The old keyword-landing layer (verbatim taxonomy terms) is
 * gone: coverage IS the asks-proved count (match-score.ts), and JD weak/gap work lives
 * on the Job-fit tab → Tailor with Mentor. Only the content-quality fixes
 * (Quantify / Verb / Cut) stay in the Fixes rail — those are CV-intrinsic.
 */
"use client"

import { useMemo } from "react"
import { useQuery } from "@tanstack/react-query"
import type { CVStructured, JDCoverageResponse, JobPathResponse, UserProfile } from "@/lib/api"
import { jobs as jobsApi, cv as cvApi } from "@/lib/api"
import { itemId } from "@/lib/cv-compose"
import { hiddenLineTexts } from "@/lib/cv/hidden-lines"
import { dataKeys } from "@/lib/domain-data"
import { asksProved, projectCoverage } from "./match-score"
import { resolvePlaygroundCompany, resolvePlaygroundTitle } from "./keyword-utils"

export interface PlaygroundModelOpts {
  /** "master" = the Main-CV surface: no job, no JD coverage. Score is the
   *  CV-intrinsic Myro Score (passed as masterScore), fixes are recruiter-check
   *  content only. Default "job". */
  mode?: "job" | "master"
  /** Myro Score (0–100) — the header meter in master mode. Ignored for jobs. */
  masterScore?: number
}

export function usePlaygroundModel(
  token: string,
  jobId: string,
  cv: CVStructured,
  profile: UserProfile | null,
  hiddenItems: Set<string>,
  opts: PlaygroundModelOpts,
) {
  // Master mode has no job → the job reads never fire (a blank jobId would
  // otherwise 404). Content-quality fixes work from the CV alone.
  const isMaster = opts.mode === "master"
  const jobPathQuery = useQuery({
    queryKey: dataKeys.jobPath(jobId),
    queryFn: () => jobsApi.path(token, jobId),
    staleTime: 5 * 60 * 1000,
    enabled: !isMaster,
  })
  const applicationsQuery = useQuery({
    queryKey: dataKeys.applications(),
    queryFn: () => jobsApi.applications(token),
    staleTime: 60_000,
    enabled: !isMaster,
  })
  // Lane C — THE JD source. The job's real requirements classified against the
  // user's career stories + CV lines (covered / partial / missing). Drives the
  // Match score (its coverage IS the score), the header requirement count, the
  // Job-fit rail, and the intake/weave gap list. Replaces job_skills taxonomy.
  const coverageQuery = useQuery<JDCoverageResponse>({
    queryKey: ["jd-coverage", jobId],
    queryFn: () => cvApi.career.jdCoverage(token, jobId),
    staleTime: 5 * 60 * 1000,
    enabled: !isMaster,
    retry: false,
  })

  const job: Partial<JobPathResponse> = jobPathQuery.data ?? {}
  const application = applicationsQuery.data?.find(a => a.job_id === jobId) ?? null
  const company = resolvePlaygroundCompany(job.company, application?.company)
  const jobTitle = resolvePlaygroundTitle(job.job_title, jobPathQuery.isLoading, application?.title)
  // A job posted with only a title is tailored against what the company most
  // likely asks, read from the role's described postings (#74). The drawer
  // shows that text and says where it came from. Prefer jobPathQuery's direct
  // job row before applicationsQuery so first arrival never races empty.
  const inferred = coverageQuery.data?.inferred_description?.trim() ?? ""
  const jdText =
    inferred ||
    (job.job_description ?? "").trim() ||
    (application?.job_description ?? "").trim()
  const jdSource = inferred ? inferredSource(coverageQuery.data, company) : null
  const sourceUrl = (job.source_url ?? application?.source_url ?? "").trim()
  const listingVenue = job.listing_venue ?? application?.listing_venue
  const listingConfidence = job.listing_confidence ?? null
  const roles = useMemo(
    () => cv.experience.map((e, i) => ({ index: i, label: `${e.role} · ${e.company}` })),
    [cv.experience],
  )

  const visibleText = useMemo(() => {
    const parts: string[] = []
    if (cv.summary && !hiddenItems.has(itemId("summary", 0, cv.summary))) parts.push(cv.summary)
    cv.experience.forEach((e, ei) => e.bullets.forEach((b, bi) => {
      if (!hiddenItems.has(itemId("exp_bullet", ei * 100 + bi, b))) parts.push(b)
    }))
    cv.projects.forEach((p, pi) => p.bullets.forEach((b, bi) => {
      if (!hiddenItems.has(itemId("proj_bullet", pi * 100 + bi, b))) parts.push(b)
    }))
    if (cv.skills_line && !hiddenItems.has(itemId("skills_line", 0, cv.skills_line))) parts.push(cv.skills_line)
    return parts.join(" ")
  }, [hiddenItems, cv])

  // Coverage counts drive the asks-proved count. Null until the parse lands (or
  // if it finds nothing) → the header shows no count, never a fabricated one.
  const coverageCounts = useMemo(() => {
    const c = coverageQuery.data
    if (!c || c.requirements.length === 0) return null
    return projectCoverage(c.requirements, hiddenLineTexts(cv, hiddenItems))
  }, [coverageQuery.data, cv, hiddenItems])
  const proof = useMemo(
    () => (isMaster ? null : asksProved(coverageCounts)),
    [isMaster, coverageCounts],
  )

  // Master: the header shows the Myro Score verbatim (radar-based; a bullet
  // rewrite never moves it).
  const masterScore = Math.round(opts.masterScore ?? 0)

  // The header requirement count — the SAME number as the Job-fit denominator
  // (coverage requirements), so the two never disagree. The gap requirements
  // seed the "Add from your experience" intake with the JD's real gaps.
  const requirements = useMemo(
    () => coverageQuery.data?.requirements ?? [],
    [coverageQuery.data],
  )
  const reqCount = requirements.length
  const gapRequirements = useMemo(
    () => requirements.filter(r => r.status === "gap").map(r => r.requirement),
    [requirements],
  )

  const visibleCount = useMemo(() => {
    let n = 0
    cv.experience.forEach((e, ei) => e.bullets.forEach((b, bi) => {
      if (!hiddenItems.has(itemId("exp_bullet", ei * 100 + bi, b))) n += 1
    }))
    cv.projects.forEach((p, pi) => p.bullets.forEach((b, bi) => {
      if (!hiddenItems.has(itemId("proj_bullet", pi * 100 + bi, b))) n += 1
    }))
    return n
  }, [hiddenItems, cv])
  const wordCount = useMemo(
    () => visibleText.trim() ? visibleText.trim().split(/\s+/).length : 0,
    [visibleText],
  )

  const sheetContact = useMemo(() => ({
    name: cv.contact?.name?.trim() || profile?.full_name?.trim() || "Your name",
    title: cv.contact?.title?.trim() || cv.experience[0]?.role || "",
    meta: [cv.contact?.email || profile?.email, cv.contact?.linkedin || profile?.linkedin_url]
      .filter(Boolean).join(" · "),
  }), [cv, profile])

  return {
    job, application, company, jobTitle, jdText, jdSource, sourceUrl, listingVenue, listingConfidence, roles,
    visibleText, masterScore, proof, coverageQuery, reqCount, gapRequirements,
    visibleCount, wordCount, sheetContact,
  }
}

/** Where an inferred description came from, in the reader's words. */
export function inferredSource(
  coverage: Pick<JDCoverageResponse, "inferred_from" | "inferred_same_company"> | undefined,
  company: string,
): string {
  const total = coverage?.inferred_from ?? 0
  const own = coverage?.inferred_same_company ?? 0
  const name = company || "the company"
  const lead = "Posted with only a title."
  if (total === 0) return `${lead} Read from the title alone.`
  const postings = total === 1 ? "1 posting" : `${total} postings`
  if (own === total) return `${lead} Read from ${postings} ${name} wrote for this role.`
  if (own === 0) return `${lead} Read from ${postings} for this role at other employers.`
  return `${lead} Read from ${postings} for this role, ${own} of them ${name}'s.`
}
