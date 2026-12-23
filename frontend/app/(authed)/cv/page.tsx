"use client"

import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react"
import { useRouter, useSearchParams } from "next/navigation"
import { useQuery, useQueryClient } from "@tanstack/react-query"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { CvScoreProgress } from "@/components/cv/cv-score-progress"
import { CvStructuredRecovery } from "@/components/cv/cv-structured-recovery"
import { tokenizedUserMessage, type CVUploadPhase } from "@/lib/cv-upload-state"
import { claimPendingAnonCv, hasPendingAnonCvClaim } from "@/lib/anon-cv-claim"
import { clearInternshipRoleReturn } from "@/lib/internship-role-return"
import { CVBaselineSkeleton } from "@/components/loading/route-loading/skeleton-mirrors/cv-baseline-skeleton"
import { CVRouteSkeleton } from "@/components/loading/route-loading/skeleton-mirrors/cv-route-skeleton"
import { CVWorkstationSkeleton } from "@/components/loading/route-loading/skeleton-mirrors/cv-workstation-skeleton"
import dynamic from "next/dynamic"
import { displayCompany } from "@/components/cv/builder/keyword-utils"

const LibraryView = dynamic(
  () => import("@/components/cv/builder/library-view").then((m) => m.LibraryView),
  { loading: () => <CVBaselineSkeleton /> },
)
const DownloadCVButton = dynamic(
  () => import("@/components/cv/download-cv-button").then((m) => m.DownloadCVButton),
)
const PlaygroundView = dynamic(
  () => import("@/components/cv/builder/playground-view").then((m) => m.PlaygroundView),
  { loading: () => <CVWorkstationSkeleton /> },
)
const MasterWorkspace = dynamic(
  () => import("@/components/cv/builder/master-workspace").then((m) => m.MasterWorkspace),
  { loading: () => <CVWorkstationSkeleton /> },
)
import { Icon } from "@/components/cv/builder/icons"
import { domainLabel } from "@/lib/domain-labels"
import {
  CVUploadFailure,
  beginCVUpload,
  type CVInterfaceSurface,
  type CVUploadFallbackSubmissionResponse,
  cv,
  jobs as jobsApi,
  getPersistedCVUploadJobId,
  recordCVUploadPickRejected,
  resumePendingCVUpload,
  type CVUploadResult,
  users,
} from "@/lib/api"
import {
  CV_UPLOAD_PROGRESS_EVENT,
  CV_UPLOAD_TERMINAL_EVENT,
  type CVUploadProgressEventDetail,
  type CVUploadTerminalEventDetail,
} from "@/lib/cv-upload-events"
import { hasPendingCVUpload } from "@/lib/cv-upload-queue"
import { jwtSub } from "@/lib/cv-resumable-upload"
import { dataKeys, invalidateCvData } from "@/lib/domain-data"
import { CV_UPLOAD_ACCEPT, CV_UPLOAD_FORMATS, preflightCVUploadFile } from "@/lib/cv-file-detect"
import { useAuth } from "@/lib/hooks/use-auth"
import { useCVPlayground } from "@/lib/hooks/use-cv-playground"
import { useViewport } from "@/mobile"
import { useXPStore } from "@/store/xpStore"
import { useParticleMoment } from "@/components/particle"

import "./cv-fonts.css"
import "./cv-sheet.css"
import "./cv-builder.css"
import "./playground-v2.css"
import "./cv-workstation.css"
import { prepHref } from "@/lib/prep-href"

type ViewMode = "baseline" | "playground" | "master-edit"

function CVPage() {
  const router = useRouter()
  const { token, ready } = useAuth()
  const queryClient = useQueryClient()
  const searchParams = useSearchParams()
  const { isDesktop, settled } = useViewport()
  const jobId = searchParams.get("jobId")
  const mentorRequested = searchParams.get("mentor") === "1"
  // ONE_PREP P6: a Preparation room's step 1 opens this job's gaps session.
  const gapsRequested = useMemo(
    () => (searchParams.get("gaps") === "1" ? { focus: searchParams.get("focus") } : null),
    [searchParams],
  )

  const [showUpload, setShowUpload] = useState(false)
  const [uploading, setUploading] = useState(false)
  const [activeUploadJobId, setActiveUploadJobId] = useState<string | null>(null)
  const [uploadResult, setUploadResult] = useState<{ skills_detected: number; score: number } | null>(null)
  const [uploadRevealFixCount, setUploadRevealFixCount] = useState<number | null>(null)
  // #6 deploy-style loading: live phase + start-time + the done-morph's Improve target.
  const [uploadPhase, setUploadPhase] = useState<CVUploadPhase | null>(null)
  const [uploadStartedAt, setUploadStartedAt] = useState<string | null>(null)
  const [biggestDrag, setBiggestDrag] = useState<string | null>(null)
  const [uploadError, setUploadError] = useState<string | null>(null)
  // Calm "we've got it" state: the mobile radio dropped the upload mid-flight,
  // the file is held durably (IndexedDB) and will auto-resume on reconnect /
  // next app load. NOT an error — the user can keep moving.
  const [uploadDeferred, setUploadDeferred] = useState(false)
  const [uploadFailureCount, setUploadFailureCount] = useState(0)
  const [lastFailureCode, setLastFailureCode] = useState<string>("unknown")
  const [lastUploadMeta, setLastUploadMeta] = useState<{ name: string; type: string; size: number } | null>(null)
  const [fallbackSubmitting, setFallbackSubmitting] = useState(false)
  const [fallbackError, setFallbackError] = useState<string | null>(null)
  const [fallbackReceipt, setFallbackReceipt] = useState<CVUploadFallbackSubmissionResponse | null>(null)
  const [dragActive, setDragActive] = useState(false)
  const [showPickerHint, setShowPickerHint] = useState(false)
  const fileInputRef = useRef<HTMLInputElement | null>(null)
  // Reentry guard: setUploading(true) is async, mobile Chrome can fire change
  // twice; the ref blocks the second call synchronously.
  const uploadInFlightRef = useRef(false)
  const applyXpChange = useXPStore((s) => s.applyXpChange)

  // WOW moment #2 — CV processing just resolved. Celebrate the reveal with a
  // centre burst once per transition into a result. (firedRef guards the
  // null→result edge so a poll-resume re-render doesn't double-fire.)
  const fireMoment = useParticleMoment()
  const cvResultFiredRef = useRef(false)
  useEffect(() => {
    if (uploadResult && !cvResultFiredRef.current) {
      cvResultFiredRef.current = true
      fireMoment({ intensity: 1.2 })
    }
    if (!uploadResult) cvResultFiredRef.current = false
  }, [uploadResult, fireMoment])

  const editParam = searchParams.get("edit")
  const view: ViewMode = jobId ? "playground" : editParam === "1" ? "master-edit" : "baseline"
  const surface: CVInterfaceSurface =
    view === "playground" ? "cv_tailor" : view === "master-edit" ? "cv_master_edit" : "cv_library"

  const playground = useCVPlayground({ token, jobId, enabled: !!ready && !!token, surface })
  const baselines = playground.baselines
  const hasBaseline = baselines.length > 0
  const cvData = playground.structured
  const bodyText = playground.currentBaseline?.body_text?.trim() ?? ""

  useEffect(() => {
    if (!uploadResult || !cvData) {
      setUploadRevealFixCount(null)
      return
    }
    let cancelled = false
    void Promise.all([
      import("@/components/cv/builder/content-checks"),
      import("@/lib/cv/screens"),
    ]).then(([checksMod, screensMod]) => {
      if (cancelled) return
      setUploadRevealFixCount(
        checksMod.runContentChecks(cvData).length + screensMod.runCvScreens(cvData).length,
      )
    })
    return () => { cancelled = true }
  }, [uploadResult, cvData])

  const profileQuery = useQuery({
    queryKey: dataKeys.profile(),
    queryFn: () => users.me(token!),
    enabled: !!ready && !!token,
    staleTime: 5 * 60 * 1000,
  })

  const applicationsQuery = useQuery({
    queryKey: dataKeys.applications(),
    queryFn: () => jobsApi.applications(token!),
    enabled: !!ready && !!token,
    staleTime: 2 * 60 * 1000,
  })

  // The old Applications tab (?view=active, legacy ?filter=closed) moved to its
  // own surface — /preparations (grill 2026-07-15). Redirect so deep links and
  // bookmarks keep working.
  const legacyView = searchParams.get("view")
  const legacyFilter = searchParams.get("filter")
  useEffect(() => {
    if (legacyView === "active" || legacyFilter === "closed") router.replace("/preparations")
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [legacyView, legacyFilter])

  useEffect(() => {
    if (ready && token && jobId) clearInternshipRoleReturn()
  }, [ready, token, jobId])

  function navigate(href: string) { router.push(href) }
  function openJob(id: string) { navigate(`/cv?jobId=${encodeURIComponent(id)}`) }
  // Editing the master is a page-level full-bleed view (same mount level as the
  // per-job PlaygroundView) — NOT a card buried in LibraryView's chrome, so the
  // editing surface has the same boundary as the playground.
  function openMasterEdit() { navigate("/cv?edit=1") }
  function backToBaseline() { navigate("/cv") }
  // Tailored export is a dedicated full-page route (Design C). Carry the match
  // score so the export header can show the JD-match pill without a refetch.

  function openFilePicker() {
    setShowUpload(true)
    setUploadError(null)
    setUploadResult(null); setUploadPhase(null); setUploadStartedAt(null)
    setFallbackError(null)
    // Defer click so dialog mount doesn't intercept the activation gesture
    requestAnimationFrame(() => fileInputRef.current?.click())
  }

  // #6 — the status payload carries no domain breakdown, so read the freshly
  // invalidated scores cache to pick the biggest-drag domain for the one
  // Improve action on the done-morph (Q4 / OPEN GAP resolution).
  const lowestDomainFromCache = useCallback((): string | null => {
    const data = queryClient.getQueryData<{ domain_scores?: Record<string, number> }>(dataKeys.scores())
    const ds = data?.domain_scores
    if (!ds) return null
    let lo: string | null = null
    let loVal = Infinity
    for (const [k, v] of Object.entries(ds)) {
      if (typeof v === "number" && v < loVal) { loVal = v; lo = k }
    }
    return lo
  }, [queryClient])

  // The reveal beat (#34 S4): strongest + weakest domain (labelled) for the
  // strong/weak callout. Reads the same freshly-invalidated scores cache.
  function strongWeakFromCache(): { strong: string | null; weak: string | null } {
    const data = queryClient.getQueryData<{ domain_scores?: Record<string, number> }>(dataKeys.scores())
    const ds = data?.domain_scores
    if (!ds) return { strong: null, weak: null }
    let hi: string | null = null, lo: string | null = null
    let hiVal = -Infinity, loVal = Infinity
    for (const [k, v] of Object.entries(ds)) {
      if (typeof v !== "number") continue
      if (v > hiVal) { hiVal = v; hi = k }
      if (v < loVal) { loVal = v; lo = k }
    }
    return {
      strong: hi ? domainLabel(hi) : null,
      weak: lo && lo !== hi ? domainLabel(lo) : null,
    }
  }

  // A retryable network interrupt/timeout on the phase-1 POST means the file is
  // already held durably and will auto-resume — the calm "we've got it" path,
  // not a failure wall (CV-upload weak-radio resilience).
  function isDeferrableUpload(err: unknown): err is InstanceType<typeof CVUploadFailure> {
    return (
      err instanceof CVUploadFailure &&
      err.retryable &&
      (err.code === "upload_post_interrupted" || err.code === "upload_post_timeout")
    )
  }

  // Shared terminal-success handling for first upload, text claim, and resume.
  const finishUploadSuccess = useCallback((result: CVUploadResult) => {
    if (result.new_coin_balance != null) applyXpChange({ newBalance: result.new_coin_balance, action: "cv_upload" })
    invalidateCvData(queryClient)
    queryClient.invalidateQueries({ queryKey: dataKeys.cvVersions(jobId) })
    queryClient.invalidateQueries({ queryKey: dataKeys.jobs() })
    queryClient.invalidateQueries({ queryKey: dataKeys.profile() })
    if (result.score == null) {
      setUploadPhase("ready")
      setActiveUploadJobId(null)
      router.push(result.redirect_to)
      return
    }
    setUploadPhase("ready")
    setBiggestDrag(lowestDomainFromCache())
    setUploadResult({ skills_detected: result.skills_detected, score: result.score })
    setUploadFailureCount(0)
    setLastFailureCode("unknown")
    setFallbackError(null)
    setFallbackReceipt(null)
    setUploadDeferred(false)
    setActiveUploadJobId(null)
  }, [applyXpChange, jobId, lowestDomainFromCache, queryClient, router])

  // The AppShell owns polling so this page can unmount while work continues.
  // When the user stays here, these events keep the existing truthful progress
  // UI in sync without creating a second poller.
  useEffect(() => {
    const onProgress = (event: Event) => {
      const { jobId: progressJobId, status } = (event as CustomEvent<CVUploadProgressEventDetail>).detail
      if (!progressJobId) return
      setActiveUploadJobId((current) => current ?? progressJobId)
      setUploadPhase(status.current_phase ?? "queued")
      if (status.started_at) setUploadStartedAt(status.started_at)
    }
    const onTerminal = (event: Event) => {
      const detail = (event as CustomEvent<CVUploadTerminalEventDetail>).detail
      if (!detail?.jobId) return
      setActiveUploadJobId((current) => current === detail.jobId ? null : current)
      if (detail.outcome === "done") {
        finishUploadSuccess(detail.result)
        return
      }
      setUploadPhase("failed")
      setLastFailureCode(detail.error instanceof CVUploadFailure ? detail.error.code : "upload_unknown_error")
      setUploadError(tokenizedUserMessage(detail.error.message))
      setUploadFailureCount((count) => count + 1)
    }
    window.addEventListener(CV_UPLOAD_PROGRESS_EVENT, onProgress)
    window.addEventListener(CV_UPLOAD_TERMINAL_EVENT, onTerminal)
    return () => {
      window.removeEventListener(CV_UPLOAD_PROGRESS_EVENT, onProgress)
      window.removeEventListener(CV_UPLOAD_TERMINAL_EVENT, onTerminal)
    }
  }, [finishUploadSuccess])

  async function handleUpload(file: File) {
    if (!token) return
    if (uploadInFlightRef.current) return  // double-fire guard
    const existingJobId = getPersistedCVUploadJobId()
    if (existingJobId) {
      setActiveUploadJobId(existingJobId)
      setShowUpload(true)
      return
    }
    setLastUploadMeta({ name: file.name, type: file.type, size: file.size })

    // Client-side preflight — catches wrong-format files before any network round-trip
    const preflight = await preflightCVUploadFile(file)
    if (!preflight.ok) {
      setUploadError(preflight.message)
      setShowUpload(true)
      recordCVUploadPickRejected(token, file, preflight.code, preflight.message)
      return
    }

    uploadInFlightRef.current = true
    setShowUpload(true)
    setUploading(true); setUploadResult(null); setUploadError(null); setUploadDeferred(false)
    setUploadPhase("queued"); setUploadStartedAt(null); setBiggestDrag(null)
    try {
      const { initial } = await beginCVUpload(token, file, "pdf_upload")
      if (initial.status === "done") {
        finishUploadSuccess({
          skills_detected: initial.skills_detected,
          score: initial.score,
          xp_charged: initial.xp_charged,
          new_coin_balance: null,
          redirect_to: initial.redirect_to,
        })
      } else if (initial.status === "processing") {
        // Acceptance ends the blocking interaction. AppShell tracks the durable
        // job while the user closes this dialog or navigates anywhere in Myro.
        setActiveUploadJobId(initial.job_id)
        setUploadPhase("queued")
        setUploadStartedAt(new Date().toISOString())
      } else {
        throw new CVUploadFailure(
          initial.error_detail ?? "CV analysis could not start.",
          initial.error_code ?? "unknown",
          initial.xp_refunded ?? false,
          initial.new_coin_balance ?? null,
        )
      }
    } catch (err) {
      if (isDeferrableUpload(err)) {
        // Radio dropped mid-upload. The file is held; auto-resume on reconnect.
        // Calm, no failure wall, no fallback escalation (CVUP weak-radio path).
        setUploadDeferred(true)
        setLastFailureCode(err.code)
      } else if (err instanceof CVUploadFailure) {
        if (err.newXpBalance != null) applyXpChange({ newBalance: err.newXpBalance, action: "cv_upload_refund" })
        setLastFailureCode(err.code)
        setUploadError(tokenizedUserMessage(err.message))
        setUploadFailureCount((n) => n + 1)
      } else {
        setLastFailureCode("upload_unknown_error")
        setUploadError(err instanceof Error ? tokenizedUserMessage(err.message) : "Could not upload CV")
        setUploadFailureCount((n) => n + 1)
      }
    } finally {
      setUploading(false)
      uploadInFlightRef.current = false
    }
  }

  // Resume a flaky-radio-interrupted upload from the durable file stash. Shared
  // by the `online` listener and the next-app-load effect. Re-deferring on a
  // fresh interrupt keeps it calm — no failure-count escalation, no fallback.
  async function resumeDeferredUpload() {
    if (!token) return
    if (uploadInFlightRef.current) return
    if (typeof navigator !== "undefined" && navigator.onLine === false) return
    // Check BEFORE opening the modal — an `online` reconnect fires on every
    // wifi blip/laptop wake regardless of what the user is doing, and
    // resumePendingCVUpload() resolves null (nothing to do) with no code path
    // to close a dialog that was opened speculatively. That left a blank
    // "Replace your Main CV" dropzone stuck open over whatever the user was
    // actually working on. Gate on real pending state first, same as the
    // mount-time resume effect below.
    const pending = await hasPendingCVUpload(jwtSub(token))
    if (!pending || uploadInFlightRef.current) return
    uploadInFlightRef.current = true
    setShowUpload(true)
    setUploading(true); setUploadResult(null); setUploadError(null); setUploadDeferred(false)
    setUploadPhase("queued"); setUploadStartedAt(null); setBiggestDrag(null)
    try {
      const result = await resumePendingCVUpload(token, (s) => {
        setUploadPhase(s.current_phase ?? null)
        if (s.started_at) setUploadStartedAt(s.started_at)
      })
      if (!result) return  // nothing pending (already resumed elsewhere)
      finishUploadSuccess(result)
    } catch (err) {
      if (isDeferrableUpload(err)) {
        setUploadDeferred(true)
        setLastFailureCode(err.code)
      } else if (err instanceof CVUploadFailure) {
        if (err.newXpBalance != null) applyXpChange({ newBalance: err.newXpBalance, action: "cv_upload_refund" })
        setLastFailureCode(err.code)
        setUploadError(tokenizedUserMessage(err.message))
        setUploadFailureCount((n) => n + 1)
      } else {
        setLastFailureCode("upload_unknown_error")
        setUploadError(err instanceof Error ? tokenizedUserMessage(err.message) : "Could not upload CV")
        setUploadFailureCount((n) => n + 1)
      }
    } finally {
      setUploading(false)
      uploadInFlightRef.current = false
    }
  }

  async function handleClaimPendingAnonCv() {
    if (!token) return
    if (uploadInFlightRef.current) return
    uploadInFlightRef.current = true
    setShowUpload(true)
    setUploading(true); setUploadResult(null); setUploadError(null); setUploadDeferred(false)
    setUploadPhase("queued"); setUploadStartedAt(null); setBiggestDrag(null)
    try {
      const claim = await claimPendingAnonCv(token)
      if (claim.claimed) finishUploadSuccess(claim.result)
      else openFilePicker()
    } catch (err) {
      if (isDeferrableUpload(err)) {
        setUploadDeferred(true)
        setLastFailureCode(err.code)
      } else if (err instanceof CVUploadFailure) {
        if (err.newXpBalance != null) applyXpChange({ newBalance: err.newXpBalance, action: "cv_upload_refund" })
        setLastFailureCode(err.code)
        setUploadError(tokenizedUserMessage(err.message))
      } else {
        setLastFailureCode("upload_unknown_error")
        setUploadError(err instanceof Error ? tokenizedUserMessage(err.message) : "Could not save CV")
      }
      setUploadFailureCount((n) => n + 1)
    } finally {
      setUploading(false)
      uploadInFlightRef.current = false
    }
  }



  async function requestUploadFallback() {
    if (!token) return
    setFallbackSubmitting(true)
    setFallbackError(null)
    try {
      const payload = await cv.requestUploadFallback(token, {
        attempts: Math.max(1, uploadFailureCount),
        reason_code: lastFailureCode || "upload_unknown_error",
        last_error: uploadError ?? undefined,
        file_name: lastUploadMeta?.name,
        file_mime: lastUploadMeta?.type,
        file_size_bytes: lastUploadMeta?.size,
        route: "/cv",
      })
      setFallbackReceipt(payload)
    } catch (err) {
      setFallbackError(err instanceof Error ? err.message : "Could not open alternate submission path.")
    } finally {
      setFallbackSubmitting(false)
    }
  }

  // Auto-open the upload picker when arriving with ?upload=1. This is the
  // FIRST-upload flow (anonymous visitor → signup → /cv?upload=1). A returning
  // user who already has a Main CV can land here too (postAuthDestination sends
  // anyone carrying a stashed anon CV) — they must NOT be auto-prompted to
  // replace it. Replacing the Main CV is a deliberate act
  // via the top-right "Update Main CV" button, never automatic.
  // Once-only — the URL is normalised after firing so a refresh doesn't re-trigger.
  const autoUploadFiredRef = useRef(false)
  useEffect(() => {
    if (!ready || !token || autoUploadFiredRef.current) return
    if (searchParams.get("upload") !== "1") return
    // Wait for versions to load before deciding — a transient empty baselines[]
    // during fetch would otherwise false-fire the picker for an existing user.
    if (playground.versionsLoading) return
    autoUploadFiredRef.current = true
    if (!hasBaseline) {
      // Claim the browser-local preview CV first; otherwise fall back to picker.
      if (hasPendingAnonCvClaim()) void handleClaimPendingAnonCv()
      else openFilePicker()
    }
    const uploadJobId = searchParams.get("jobId")?.trim()
    router.replace(uploadJobId ? `/cv?jobId=${encodeURIComponent(uploadJobId)}` : "/cv", { scroll: false })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ready, token, searchParams, playground.versionsLoading, hasBaseline])

  // Rejoin the shell-owned lifecycle when /cv is opened during an analysis.
  useEffect(() => {
    if (!token || !ready) return
    const persistedJobId = getPersistedCVUploadJobId()
    if (!persistedJobId) return
    setShowUpload(true); setUploadError(null)
    setActiveUploadJobId(persistedJobId)
    setUploadPhase("queued"); setUploadStartedAt(null); setBiggestDrag(null)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [token, ready])

  // Resume a flaky-radio-interrupted upload (phase-1 POST never landed → no
  // job_id, only the durable file stash). On next app load: if a pending file
  // exists, resume immediately when online, or show the calm "we'll finish when
  // you're back online" state when offline. The job_id resume above owns the
  // landed-but-parsing case, so skip when a job_id is present.
  useEffect(() => {
    if (!token || !ready || uploadInFlightRef.current) return
    if (getPersistedCVUploadJobId()) return
    let cancelled = false
    void (async () => {
      const pending = await hasPendingCVUpload(jwtSub(token))
      if (cancelled || !pending || uploadInFlightRef.current) return
      if (typeof navigator !== "undefined" && navigator.onLine === false) {
        setShowUpload(true); setUploadDeferred(true)
        return
      }
      void resumeDeferredUpload()
    })()
    return () => { cancelled = true }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [token, ready])

  // Auto-resume the instant the radio comes back (the calm-deferred recovery).
  useEffect(() => {
    if (!token || !ready) return
    function onOnline() { void resumeDeferredUpload() }
    window.addEventListener("online", onOnline)
    return () => window.removeEventListener("online", onOnline)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [token, ready])

  // Single source of truth for "is the page bootstrapped enough to show content?".
  // `hasBaseline` is derived from versionsQuery, so the empty / library / playground
  // branches below are only honest once that query has SETTLED — an in-flight
  // versionsQuery means baselines[] is transiently empty, which is "unknown", not
  // "no CV". Showing the empty state in that window asserts a false fact to a
  // veteran ("No CV uploaded yet") → distress. Same invariant the auto-upload
  // picker effect guards with `if (playground.versionsLoading) return`; both sites
  // must wait for versions before deciding. `versionsLoading` is React Query
  // `isLoading` (first load, no cache) — not `isFetching` — so background refetches
  // never re-trigger the skeleton.
  const bootstrapping = !ready || profileQuery.isLoading || playground.versionsLoading
  // ONE skeleton per destination, and it is the same one loading.tsx already
  // painted — so the route boundary handing over to the page is a continuation,
  // not a relayout. Three different geometries used to take turns here.
  if (bootstrapping) return view === "baseline" ? <CVBaselineSkeleton /> : <CVWorkstationSkeleton />

  // A CV is in the pipe: either transferring right now, or landed and parsing on
  // the server (job id persisted, modal closable). The empty state below must not
  // assert "No CV yet" or re-offer Upload in that window — the user just handed
  // one over, and the anon-claim landing (/cv?upload=1) hits this every time.
  const uploadBusy = uploading || !!activeUploadJobId

  const displayedUploadError = uploadError ? tokenizedUserMessage(uploadError) : null
  const surfacedError = playground.error ? tokenizedUserMessage(playground.error) : displayedUploadError
  const jobApp = jobId ? (applicationsQuery.data ?? []).find(a => a.job_id === jobId) : undefined
  const phoneJob = settled && !isDesktop && view === "playground" && !!jobId && !!cvData
  const phoneOpenJob = phoneJob && jobId && cvData ? {
    jobId,
    company: displayCompany(playground.selectedVersion?.company_name) || displayCompany(jobApp?.company),
    title: playground.selectedVersion?.job_title || jobApp?.title || "",
    versionId: playground.selectedVersion?.id ?? null,
    versionBelongsToJob: Boolean(playground.selectedVersion?.job_id),
    locationCity: jobApp?.location_city ?? jobApp?.location ?? null,
    locationMode: jobApp?.location_mode ?? jobApp?.work_mode ?? null,
    hiddenItems: Array.from(playground.hiddenItems),
    sectionOrder: playground.sectionOrder,
    footerMarkHidden: playground.selectedVersion?.footer_mark_hidden ?? false,
    save: playground.saveJobCv,
    setItemsHidden: playground.setItemsHidden,
    onTailored: playground.selectVersion,
    sourceUrl: jobApp?.source_url ?? null,
    listingVenue: jobApp?.listing_venue ?? null,
    mentorRequested,
    gapsRequested,
  } : null

  return (
    <>
      <div className="cvb-scope">
        {/* LibraryView is a self-contained full-bleed surface that owns its own
            padding (tm-lib-main); when it renders, the page wrapper goes flush
            so the two don't stack a double inset (the dead gap above the toggle). */}
        <div className={`cvb-page${hasBaseline && (view === "baseline" || phoneJob) ? " cvb-page--flush" : ""}`}>
          {/* No baseline yet — onboarding empty state */}
          {!hasBaseline && !playground.versionsError && (
            <>
              <div className="cvb-page-head">
                <div>
                  <h1 className="cvb-page-title">
                    {uploadBusy ? "Reading your CV" : "Upload your Main CV"}
                  </h1>
                  <p className="cvb-page-sub">
                    {uploadBusy
                      ? "This takes about a minute. You can keep using Myro while it runs."
                      : "This is the CV Myro reads. Every tailored copy starts from it."}
                  </p>
                </div>
                {/* No second upload door while one CV is already in the pipe —
                    offering the action the user just took reads as a lost file. */}
                {!uploadBusy && (
                  <Button onClick={openFilePicker}>
                    <Icon name="download" size={14} style={{ transform: "rotate(180deg)" }}/> Upload Main CV
                  </Button>
                )}
              </div>
              <div style={{
                padding: 48, textAlign: "center",
                color: "var(--tm-text-faint)",
                border: "1px dashed var(--tm-border-soft)",
                borderRadius: 10,
                background: "var(--tm-surface)",
              }}>
                <Icon name="file" size={28} style={{ color: "var(--tm-interactive)", marginBottom: 12 }}/>
                <div style={{ fontSize: "var(--tm-fs-heading)", color: "var(--tm-text)", marginBottom: 6 }}>
                  {uploadBusy ? "Your CV is with Myro" : "No CV yet"}
                </div>
                <div style={{ fontSize: "var(--tm-fs-caption)", color: "var(--tm-text-muted)" }}>
                  {uploadBusy
                    ? "Your score lands here the moment it is ready."
                    : "Myro reads it, scores it, and tailors a copy for each job you save."}
                </div>
              </div>
            </>
          )}

          {/* Viewport still settling for a ready CV — brief skeleton only while
              viewport settles. Never trap a user whose cv_structured is missing
              behind a silent skeleton; show honest preparing/recovery UI instead. */}
          {hasBaseline && view === "playground" && cvData && !settled && <CVWorkstationSkeleton />}

          {hasBaseline && view !== "baseline" && !cvData && (
            <div className="px-4 py-12">
              <CvStructuredRecovery
                mode={playground.layoutTimedOut ? "stalled" : "preparing"}
                context={view === "playground" ? "tailor" : "edit"}
                isRetrying={playground.versionsFetching}
                onRetry={playground.retryLayout}
                onReplaceCV={openFilePicker}
                backHref="/cv"
                backLabel="Back to Main CV"
              />
            </div>
          )}

          {hasBaseline && (view === "baseline" || phoneJob) && (
            <LibraryView
              token={token!}
              cv={cvData}
              currentBaseline={playground.currentBaseline}
              allVersions={playground.allVersions}
              applications={applicationsQuery.data ?? []}
              profile={profileQuery.data ?? null}
              onOpenJob={openJob}
              onReplaceCV={openFilePicker}
              onEditMaster={openMasterEdit}
              openJob={phoneOpenJob}
              onCloseJob={backToBaseline}
              layoutTimedOut={playground.layoutTimedOut}
              layoutRetrying={playground.versionsFetching}
              onRetryLayout={playground.retryLayout}
            />
          )}

          {hasBaseline && view === "master-edit" && cvData && (
            <MasterWorkspace
              token={token!}
              baseline={playground.currentBaseline}
              allVersions={playground.allVersions}
              cv={cvData}
              profile={profileQuery.data ?? null}
              onDone={backToBaseline}
            />
          )}

          {hasBaseline && settled && isDesktop && view === "playground" && jobId && cvData && (
            <PlaygroundView
              token={token!}
              jobId={jobId}
              playground={playground}
              cv={cvData}
              profile={profileQuery.data ?? null}
              onBackToBaseline={backToBaseline}
              externalError={surfacedError}
              mentorRequested={mentorRequested}
              gapsRequested={gapsRequested}
            />
          )}

          {playground.versionsError && !hasBaseline && !bodyText && (
            <div className="px-4 py-12">
              <CvStructuredRecovery
                mode="stalled"
                context="library"
                isRetrying={playground.versionsFetching}
                onRetry={() => { playground.refetchVersions() }}
                onReplaceCV={openFilePicker}
              />
            </div>
          )}

        </div>
      </div>

      {/* Persistent file input — outside Dialog so mobile picker resume never unmounts it */}
      <input
        ref={fileInputRef}
        id="cv-upload-input"
        type="file"
        accept={CV_UPLOAD_ACCEPT}
        style={{ position: "fixed", width: 1, height: 1, opacity: 0, pointerEvents: "none", left: -9999, top: -9999 }}
        onChange={(e) => {
          const f = e.target.files?.[0]
          e.target.value = ""
          if (f) handleUpload(f)
        }}
      />

      {/* Upload modal */}
      <Dialog
        open={showUpload}
        onOpenChange={(o) => {
          if (uploading) return
          setShowUpload(o)
          if (!o) {
            setUploadResult(null)
            if (!activeUploadJobId) { setUploadPhase(null); setUploadStartedAt(null) }
          }
        }}
      >
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{hasBaseline ? "Replace your Main CV" : "Upload your Main CV"}</DialogTitle>
            <DialogDescription>
              {hasBaseline
                ? "This becomes your new Main CV. Existing tailored CVs stay in your library."
                : "Myro pulls out your skills and splits the CV into sections you can edit."}
            </DialogDescription>
          </DialogHeader>
          {uploading || activeUploadJobId || uploadResult ? (
            <>
              <CvScoreProgress
                status={uploadResult ? "done" : "processing"}
                phase={uploadPhase}
                startedAt={uploadStartedAt}
                done={uploadResult ? {
                  score: Math.round(uploadResult.score),
                  skillsDetected: uploadResult.skills_detected,
                  biggestDragDomain: biggestDrag,
                  // Same fact the market nudge reads, so the two never disagree
                  // about whether this user still owes the spine a target.
                  // `is_set`, not an empty scoping key: someone whose scope is blank still
                  // named the work, and telling them to pick a target they can see on
                  // Career Path is how a product reads as broken.
                  needsTarget: !(profileQuery.data?.direction?.is_set ?? false),
                  reveal: cvData && uploadRevealFixCount != null ? {
                    fixCount: uploadRevealFixCount,
                    strongDomain: strongWeakFromCache().strong,
                    weakDomain: strongWeakFromCache().weak,
                  } : undefined,
                  downloadSlot: token ? (
                    <DownloadCVButton
                      token={token}
                      baseline={playground.currentBaseline}
                      cv={cvData}
                      fullName={profileQuery.data?.full_name}
                      className="csp-done-download"
                      label="Download your CV"
                    />
                  ) : null,
                } : null}
              />
              {activeUploadJobId && !uploading && (
                <div className="cvb-upload-continue" role="status">
                  <span>We’ll notify you here when your score is ready.</span>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => { setShowUpload(false); router.push("/market") }}
                  >
                    Browse jobs
                  </Button>
                </div>
              )}
              {uploadResult?.skills_detected === 0 && (
                <div style={{
                  marginTop: 14, padding: "12px 14px",
                  borderLeft: "2px solid var(--tm-interactive)",
                  borderRadius: "var(--tm-radius-sm)",
                  background: "var(--tm-int-bg-subtle)",
                  fontSize: "var(--tm-fs-body)", color: "var(--tm-text-muted)", lineHeight: 1.55,
                }}>
                  <div style={{ fontWeight: 600, color: "var(--tm-text)", marginBottom: 6 }}>
                    No skills found — try this, then re-upload:
                  </div>
                  <ul style={{ margin: 0, paddingLeft: 18, display: "flex", flexDirection: "column", gap: 4 }}>
                    <li>Name your tools and technologies — e.g. Python, Figma, SQL.</li>
                    <li>List bullet-point achievements, not just job titles.</li>
                    <li>Add a dedicated Skills section before re-uploading.</li>
                  </ul>
                </div>
              )}
            </>
          ) : uploadDeferred ? (
            <div className="cvb-upload-deferred" role="status">
              <span className="cvb-upload-deferred-icon"><Icon name="upload" size={20} /></span>
              <div className="cvb-upload-deferred-title">Saved — we&rsquo;ll finish when you&rsquo;re back online</div>
              <p className="cvb-upload-deferred-body">
                Weak signal interrupted the upload. We&rsquo;re holding{" "}
                {lastUploadMeta?.name ? <strong>{lastUploadMeta.name}</strong> : "your CV"} and it
                uploads itself the moment your connection returns. You can keep using Myro.
              </p>
              <button
                type="button"
                className="cvb-upload-deferred-retry"
                onClick={() => void resumeDeferredUpload()}
              >
                Try now
              </button>
            </div>
          ) : (
            <>
              <button
                type="button"
                autoFocus
                onClick={() => fileInputRef.current?.click()}
                onDragOver={(e) => { e.preventDefault(); setDragActive(true) }}
                onDragLeave={() => setDragActive(false)}
                onDrop={(e) => {
                  e.preventDefault(); setDragActive(false)
                  const f = e.dataTransfer.files?.[0]
                  if (f) handleUpload(f)
                }}
                className={`cvb-upload-drop${dragActive ? " is-drag" : ""}${displayedUploadError ? " is-error" : ""}`}
              >
                <span className="cvb-upload-icon"><Icon name="upload" size={22} /></span>
                <span className="cvb-upload-label">
                  {displayedUploadError ? "Pick another file" : "Drop your CV here, or click to browse"}
                </span>
                <span className="cvb-upload-formats">{CV_UPLOAD_FORMATS} · up to 10MB</span>
              </button>
              {displayedUploadError && (
                <div style={{
                  marginTop: 10, padding: "8px 12px",
                  border: "1px solid var(--tm-border-soft)",
                  borderRadius: "var(--tm-radius-sm)",
                  color: "var(--tm-text)", fontSize: "var(--tm-fs-caption)",
                }}>
                  <div>{displayedUploadError}</div>
                  {displayedUploadError.toLowerCase().startsWith("out of tokens") && (
                    <button
                      type="button"
                      onClick={() => router.push(prepHref({ step: 2 }))}
                      style={{
                        marginTop: 8, padding: 0, background: "none", border: "none",
                        color: "var(--tm-interactive)", fontSize: "var(--tm-fs-caption)", cursor: "pointer",
                        textDecoration: "underline",
                      }}
                    >
                      Earn 50 Myro Coins from a practice session →
                    </button>
                  )}
                </div>
              )}
              {uploadFailureCount >= 3 && (
                <div style={{
                  marginTop: 12,
                  padding: "10px 12px",
                  borderRadius: "var(--tm-radius-sm)",
                  border: "1px solid var(--tm-int-border)",
                  background: "var(--tm-int-bg-wash)",
                }}>
                  <div style={{ fontSize: "var(--tm-fs-caption)", color: "var(--tm-text)", marginBottom: 8 }}>
                    Still blocked after multiple tries? Open alternate submission fallback.
                  </div>
                  <button
                    type="button"
                    onClick={requestUploadFallback}
                    disabled={fallbackSubmitting}
                    style={{
                      padding: "8px 12px",
                      borderRadius: "var(--tm-radius-sm)",
                      border: "none",
                      background: "var(--tm-interactive)",
                      color: "var(--tm-interactive-fg)",
                      fontSize: "var(--tm-fs-caption)",
                      fontWeight: 600,
                      cursor: fallbackSubmitting ? "not-allowed" : "pointer",
                      opacity: fallbackSubmitting ? 0.72 : 1,
                    }}
                  >
                    {fallbackSubmitting ? "Opening fallback…" : "Get alternate submission link"}
                  </button>
                  {fallbackError && (
                    <div style={{ marginTop: 8, fontSize: "var(--tm-fs-caption)", color: "var(--tm-danger)" }}>{fallbackError}</div>
                  )}
                  {fallbackReceipt && (
                    <div style={{ marginTop: 8, fontSize: "var(--tm-fs-caption)", color: "var(--tm-text)" }}>
                      Ticket {fallbackReceipt.support_token} created.{" "}
                      <a
                        href={fallbackReceipt.alternate_submission_url}
                        target="_blank"
                        rel="noopener noreferrer"
                        style={{ color: "var(--tm-interactive)", textDecoration: "none" }}
                      >
                        Open alternate submission ↗
                      </a>
                    </div>
                  )}
                </div>
              )}
              <div className="cvb-upload-foot">
                {/* Picker troubleshooting — progressive, surfaces only on demand
                    (native greyed-out picker produces no error to gate on). */}
                <button
                  type="button"
                  className="cvb-upload-hint-toggle"
                  aria-expanded={showPickerHint}
                  onClick={() => setShowPickerHint((v) => !v)}
                >
                  Can&apos;t select your file?
                </button>
                {showPickerHint && (
                  <p className="cvb-upload-hint-body">
                    If files look greyed out, click <em>Options</em> (bottom-left of the picker) and switch the file-type dropdown to <em>All Files</em>.
                  </p>
                )}
                {/* Privacy clarity before upload — beta-1 P0 trust signal. */}
                <p className="cvb-upload-privacy">
                  Only you can see your CV.{" "}
                  <a href="/security" target="_blank" rel="noopener noreferrer">
                    How we handle your data ↗
                  </a>
                </p>
              </div>
            </>
          )}
        </DialogContent>
      </Dialog>

    </>
  )
}

export default function CVPageWithSuspense() {
  return (
    // Door-aware, like loading.tsx. Unconditional CvSkeleton here put a
    // baseline-shaped flash between two workstation-shaped skeletons on
    // ?jobId / ?edit=1 — the exact relayout f00bf6fd removed from the two
    // boundaries either side of it.
    <Suspense fallback={<CVRouteSkeleton />}>
      <CVPage />
    </Suspense>
  )
}
