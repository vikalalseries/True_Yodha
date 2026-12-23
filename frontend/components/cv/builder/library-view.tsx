/**
 * CV Library Atelier — main workspace surface for /cv (no jobId).
 *
 * Views: CV (the Main CV, full width) · Stories (the Career Story Reservoir) ·
 * Memory (what Myro remembers). The old "Active" applications view moved to its
 * own surface — /preparations (grill 2026-07-15); the /cv page redirects the
 * legacy ?view=active / ?filter=closed deep links there.
 */
"use client"

import { useEffect, useState } from "react"
import { useSearchParams } from "next/navigation"
import Link from "next/link"
import type { ApplicationResponse, CVStructured, CVVersion, UserProfile } from "@/lib/api"
import type { OpenJobCv } from "@/lib/cv/open-document"
import dynamic from "next/dynamic"
import { ForwardPassPanel } from "./forward-pass-panel"
import { DesktopCvFlowRibbon, FlowRibbon } from "./flow-ribbon"
import { I, LIcon } from "./library-icons"
import { useViewport } from "@/mobile"

const CvTabView = dynamic(() => import("./cv-tab-view").then((m) => m.CvTabView))
const MemoryPanel = dynamic(() => import("./memory-panel").then((m) => m.MemoryPanel))
const ReservoirProfile = dynamic(() => import("./reservoir-profile").then((m) => m.ReservoirProfile))
const MobileCVHub = dynamic(() => import("../mobile/mobile-cv-hub").then((m) => m.MobileCVHub))
const CVRewriteCard = dynamic(() => import("@/components/apply-pack/cv-rewrite-card").then((m) => m.CVRewriteCard))
const LinkedInCheckCard = dynamic(() => import("@/components/apply-pack/linkedin-check-card").then((m) => m.LinkedInCheckCard))
const PackOffer = dynamic(() => import("@/components/apply-pack/pack-offer").then((m) => m.PackOffer))
import "./library-view.css"
import "../mobile/mobile-cv-hub.css"
import "../mobile/mobile-cv-editor.css"
import { CvLayoutStatusBanner, CvStructuredRecovery } from "@/components/cv/cv-structured-recovery"

type View = "cv" | "stories" | "memory"

interface LibraryViewProps {
  token: string
  cv: CVStructured | null
  currentBaseline: CVVersion | null
  allVersions?: readonly CVVersion[]
  applications: ApplicationResponse[]
  profile: UserProfile | null
  onOpenJob: (jobId: string) => void
  onReplaceCV: () => void
  onEditMaster: () => void
  /** Phone: the tailored CV that is open. Absent on the Main CV. */
  openJob?: OpenJobCv | null
  onCloseJob?: () => void
  /** Structured layout wait/recovery state when `cv` is null. */
  layoutTimedOut?: boolean
  layoutRetrying?: boolean
  onRetryLayout?: () => void
}

export function LibraryView({
  token, cv, currentBaseline, allVersions, applications, profile, onOpenJob, onReplaceCV, onEditMaster,
  openJob = null, onCloseJob, layoutTimedOut = false, layoutRetrying = false, onRetryLayout,
}: LibraryViewProps) {
  const searchParams = useSearchParams()
  const { isDesktop } = useViewport()

  // `?master=1` (dashboard "Door 2") lands on the CV view; ?view=active and the
  // old ?filter=closed are redirected to /preparations by the page before this
  // renders, so they need no branch here.
  const viewParam = searchParams.get("view")
  const view: View =
    viewParam === "stories" ? "stories"
    : viewParam === "memory" ? "memory"
    : "cv"

  const isNewUser = applications.length === 0

  if (!isDesktop) {
    if (view === "stories") {
      return (
        <div className="tm-mcv-stories">
          <FlowRibbon view={view} />
          <ReservoirProfile token={token} applications={applications} onOpenJob={onOpenJob} />
        </div>
      )
    }
    if (view === "memory") {
      return (
        <div className="tm-mcv-stories">
          <FlowRibbon view={view} />
          <MemoryPanel token={token} />
        </div>
      )
    }
    if (openJob && cv) {
      return (
        <MobileCVHub
          token={token}
          cv={cv}
          currentBaseline={currentBaseline}
          allVersions={allVersions}
          profile={profile}
          onOpenJob={onOpenJob}
          onReplaceCV={onReplaceCV}
          openJob={openJob}
          onCloseJob={onCloseJob}
        />
      )
    }
    if (!cv) {
      const text = currentBaseline?.body_text?.trim() ?? ""
      return (
        <div className="tm-mcv-stories">
          <FlowRibbon
            view={view}
            actions={(
              <>
                <Link href="/cv?view=stories" className="tm-lib-btn sm">Add points</Link>
                <button type="button" className="tm-lib-btn primary sm" onClick={onReplaceCV}>
                  {text ? "Replace" : "Upload Main CV"}
                </button>
              </>
            )}
          />
          <div className="p-4">
            {text ? (
              <>
                <CvLayoutStatusBanner
                  mode={layoutTimedOut ? "stalled" : "preparing"}
                  isRetrying={layoutRetrying}
                  onRetry={() => { onRetryLayout?.() }}
                  onReplaceCV={onReplaceCV}
                />
                <pre className="whitespace-pre-wrap text-sm leading-6 text-[var(--tm-text)]">{text}</pre>
              </>
            ) : (
              <CvStructuredRecovery
                mode={layoutTimedOut ? "stalled" : "preparing"}
                context="library"
                isRetrying={layoutRetrying}
                onRetry={() => { onRetryLayout?.() }}
                onReplaceCV={onReplaceCV}
              />
            )}
          </div>
        </div>
      )
    }
    return (
      <MobileCVHub
        token={token}
        cv={cv}
        currentBaseline={currentBaseline}
        allVersions={allVersions}
        profile={profile}
        onOpenJob={onOpenJob}
        onReplaceCV={onReplaceCV}
      />
    )
  }

  return (
    <div className="tm-lib-scope">
      <div className="tm-lib-root">
        <div className="tm-lib-main">
          <DesktopCvFlowRibbon
            view={view}
            hasCv={!!cv}
            onReplaceCV={onReplaceCV}
          />

          {/* ── CV view: the Main CV, or a per-job tailored copy ────────── */}
          {view === "cv" && (
            <div className="tm-lib-doc">
              {/* Myro does not backfill — it brings a returning user forward when
                  they open their CV. That happens on THIS view, so it says so on
                  this view, and hands over the questions it raised. */}
              <ForwardPassPanel token={token} />
              {isNewUser && <WorkspaceIntroCard />}
              <CvTabView
                token={token}
                cv={cv}
                currentBaseline={currentBaseline}
                applications={applications}
                profile={profile}
                onEditMaster={onEditMaster}
                onOpenJob={onOpenJob}
                onReplaceCV={onReplaceCV}
                layoutTimedOut={layoutTimedOut}
                layoutRetrying={layoutRetrying}
                onRetryLayout={onRetryLayout}
                showHistory={false}
              />
              <CVRewriteCard token={token} />
              {cv ? <PackOffer token={token} /> : null}
              {cv ? <LinkedInCheckCard token={token} /> : null}
            </div>
          )}

          {/* ── Stories view: the Career Story Reservoir behind the CV ── */}
          {view === "stories" && (
            <ReservoirProfile
              token={token}
              applications={applications}
              onOpenJob={onOpenJob}
            />
          )}

          {/* ── Memory view: what Myro remembers, yours to edit/forget ── */}
          {view === "memory" && <MemoryPanel token={token} />}
        </div>
      </div>
    </div>
  )
}

// One-time orientation for new users (no applications yet). Persisted per-device
// via localStorage — mirrors the market feed PEEK-hint pattern. Established users
// never see it (gated on applications.length === 0 by the caller).
const INTRO_SEEN_KEY = "tm-cv-intro-seen-v1"

const INTRO_STEPS: { d: string; title: string; body: string }[] = [
  { d: I.file, title: "Keep one Main CV", body: "Your source of truth. Edit it once — every tailored copy starts from here." },
  { d: I.target, title: "Target a job", body: "Open a job from Browse and we spin up a copy tuned to that role." },
  { d: I.pulse, title: "Track to the offer", body: "Each copy moves through saved → applied → interviewing → offer." },
]

function WorkspaceIntroCard() {
  // Start hidden so SSR and first client paint agree; reveal in an effect once
  // we can read localStorage. Avoids a hydration flash and an SSR mismatch.
  const [show, setShow] = useState(false)

  useEffect(() => {
    if (typeof window === "undefined") return
    try {
      if (!window.localStorage.getItem(INTRO_SEEN_KEY)) setShow(true)
    } catch { /* private mode — skip the card rather than crash */ }
  }, [])

  function dismiss() {
    setShow(false)
    try { window.localStorage.setItem(INTRO_SEEN_KEY, "1") } catch { /* quota / private mode */ }
  }

  if (!show) return null

  return (
    <section className="tm-lib-intro tm-lib-fade-in" aria-label="How the CV workspace works">
      <div className="tm-lib-intro-head">
        <h2 className="tm-lib-intro-title">Welcome to your CV workspace</h2>
        <button type="button" className="tm-lib-intro-close tm-dismiss-action" onClick={dismiss} aria-label="Dismiss intro">
          <LIcon d={I.close} size={15}/>
        </button>
      </div>
      <ol className="tm-lib-intro-steps">
        {INTRO_STEPS.map((step, i) => (
          <li key={step.title} className="tm-lib-intro-step">
            <span className="tm-lib-intro-step-icon"><LIcon d={step.d} size={16}/></span>
            <div>
              <div className="tm-lib-intro-step-title">
                <span className="tm-lib-intro-step-num">{i + 1}</span>{step.title}
              </div>
              <p className="tm-lib-intro-step-body">{step.body}</p>
            </div>
          </li>
        ))}
      </ol>
      <div className="tm-lib-intro-foot">
        <button type="button" className="tm-lib-btn primary sm" onClick={dismiss}>Got it</button>
      </div>
    </section>
  )
}
