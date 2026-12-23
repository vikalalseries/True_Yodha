"use client"

import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import { cv as cvApi, type CVStructured, type CVVersion, type UserProfile } from "@/lib/api"
import { FinishTailoringLane } from "@/components/cv/builder/finish-tailoring-lane"
import { ForwardPassPanel } from "@/components/cv/builder/forward-pass-panel"
import { Icon } from "@/components/cv/builder/icons"
import { ApplyCapturePrompt } from "@/components/jobs/apply-capture-prompt"
import { useApplyCapture } from "@/components/jobs/use-apply-capture"
import { useSectionTitles } from "@/components/cv/section-titles-provider"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { formatRelativeAge } from "@/lib/format"
import { selectVisibleCV } from "@/lib/cv/visible-cv"
import { applyLinkAttrs } from "@/lib/jobs/apply-transport"
import dynamic from "next/dynamic"
import { MobileDocumentPreview } from "./mobile-document-preview"
import type { OpenJobCv } from "@/lib/cv/open-document"
import { mobileJobPrimaryStep, previewContact, type MobileCVSection, withContact } from "./mobile-cv-model"

const MobileMainEditor = dynamic(() =>
  import("./mobile-main-editor").then((m) => m.MobileMainEditor),
)
const CVExportView = dynamic(() =>
  import("@/components/cv/builder/cv-export-view").then((m) => m.CVExportView),
)
const MobileCVHistory = dynamic(() =>
  import("./mobile-cv-history").then((m) => m.MobileCVHistory),
)
const MobileTailorMentor = dynamic(() =>
  import("./mobile-tailor-mentor").then((m) => m.MobileTailorMentor),
)
const CVRewriteCard = dynamic(() =>
  import("@/components/apply-pack/cv-rewrite-card").then((m) => m.CVRewriteCard),
)
const LinkedInCheckCard = dynamic(() =>
  import("@/components/apply-pack/linkedin-check-card").then((m) => m.LinkedInCheckCard),
)
const PackOffer = dynamic(() =>
  import("@/components/apply-pack/pack-offer").then((m) => m.PackOffer),
)

interface Props {
  token: string
  cv: CVStructured
  currentBaseline: CVVersion | null
  allVersions?: readonly CVVersion[]
  profile: UserProfile | null
  onOpenJob: (jobId: string) => void
  onReplaceCV: () => void
  /** The tailored CV open on this phone. Edits and export use it, not the Main CV. */
  openJob?: OpenJobCv | null
  onCloseJob?: () => void
}

export function MobileCVHub({
  token,
  cv: rawCv,
  currentBaseline,
  allVersions,
  profile,
  onOpenJob,
  onReplaceCV,
  openJob = null,
  onCloseJob,
}: Props) {
  const cv = withContact(rawCv)
  const [mode, setMode] = useState<"hub" | "edit" | "export">("hub")
  const [editorSection, setEditorSection] = useState<MobileCVSection | null>(null)
  const [moreOpen, setMoreOpen] = useState(false)
  const [historyOpen, setHistoryOpen] = useState(false)
  const [tailored, setTailored] = useState(Boolean(openJob?.versionBelongsToJob))
  const [downloaded, setDownloaded] = useState(false)
  const submittedSnapshotWritten = useRef(false)
  const contact = previewContact(cv, profile)
  const sectionTitles = useSectionTitles()
  const hiddenSet = useMemo(
    () => new Set(openJob ? openJob.hiddenItems : (currentBaseline?.hidden_items ?? [])),
    [openJob, currentBaseline?.hidden_items],
  )
  const footerMarkHidden = openJob ? openJob.footerMarkHidden : (currentBaseline?.footer_mark_hidden ?? true)

  useEffect(() => {
    setTailored(Boolean(openJob?.versionBelongsToJob))
    setDownloaded(false)
    submittedSnapshotWritten.current = false
  }, [openJob?.jobId, openJob?.versionBelongsToJob])

  const recordSubmittedCv = useCallback(async () => {
    if (!openJob?.jobId || submittedSnapshotWritten.current) return
    const visible = selectVisibleCV(cv, hiddenSet, openJob.sectionOrder, sectionTitles)
    await cvApi.applySnapshot(token, {
      job_id: openJob.jobId,
      cv_snapshot: {
        title: openJob.title,
        company: openJob.company,
        score: 0,
        structured: visible,
        hidden: Array.from(hiddenSet),
      },
      cv_version_id: openJob.versionId,
      applied_url: openJob.sourceUrl ?? null,
    }).catch(() => {})
    submittedSnapshotWritten.current = true
  }, [openJob, cv, hiddenSet, sectionTitles, token])

  const capture = useApplyCapture({
    token,
    job: {
      job_id: openJob?.jobId ?? "",
      source_url: openJob?.sourceUrl ?? null,
      company: openJob?.company || null,
      listing_venue: openJob?.listingVenue ?? null,
    },
    surface: "other",
    intentSurface: "cv_playground",
    onSubmitted: recordSubmittedCv,
  })
  const hasApplyUrl = Boolean(openJob && capture.target.url && capture.target.actionLabel)
  const primaryStep = openJob
    ? mobileJobPrimaryStep({ tailored, downloaded, hasApplyUrl })
    : null

  function openEditor(section: MobileCVSection | null = null) {
    setEditorSection(section)
    setMode("edit")
  }

  if (mode === "edit") {
    return (
      <MobileMainEditor
        key={openJob?.jobId ?? "master"}
        token={token}
        profile={profile}
        cv={cv}
        allVersions={allVersions}
        baselineId={currentBaseline?.id ?? null}
        initialSection={editorSection}
        onClose={() => setMode("hub")}
        job={openJob ? {
          jobId: openJob.jobId,
          versionId: openJob.versionId,
          locationCity: openJob.locationCity,
          locationMode: openJob.locationMode,
          hidden: openJob.hiddenItems,
          save: openJob.save,
        } : undefined}
      />
    )
  }

  if (mode === "export") {
    return (
      <CVExportView
        token={token}
        cv={cv}
        hidden={hiddenSet}
        contact={contact}
        profile={profile}
        context={openJob ? "tailored" : "master"}
        versionId={openJob ? (openJob.versionBelongsToJob ? openJob.versionId : null) : (currentBaseline?.id ?? null)}
        footerMarkHidden={footerMarkHidden}
        sectionOrder={openJob?.sectionOrder}
        company={openJob?.company}
        jobTitle={openJob?.title}
        jobId={openJob?.jobId}
        mobile
        onBack={() => setMode("hub")}
        onFixContact={() => openEditor("contact")}
        onDownloaded={() => setDownloaded(true)}
      />
    )
  }

  return (
    <div className="tm-mcv-hub">
      <header className="tm-mcv-hub-head">
        {openJob && onCloseJob ? (
          <Button
            type="button"
            variant="ghost"
            size="icon-md"
            className="min-h-[44px] min-w-[44px]"
            aria-label="Back to your CVs"
            onClick={onCloseJob}
          >
            <Icon name="chevron-right" size={22} style={{ transform: "rotate(180deg)" }} />
          </Button>
        ) : null}
        <div>
          <h1>{openJob ? (openJob.company || openJob.title || "CV") : "My CV"}</h1>
        </div>
        {openJob ? null : (
          <Button
            type="button"
            variant="ghost"
            size="icon-md"
            className="min-h-[44px] min-w-[44px]"
            aria-label="More CV actions"
            onClick={() => setMoreOpen(true)}
          >
            <Icon name="settings" />
          </Button>
        )}
      </header>

      {openJob ? null : <ForwardPassPanel token={token} />}

      <FinishTailoringLane token={token} onOpenJob={onOpenJob} />

      <section className="tm-mcv-main" aria-labelledby="tm-mcv-main-title">
        <header>
          <h2 id="tm-mcv-main-title"><Icon name="file" size={18} /> {openJob ? (openJob.title || "CV") : "Main CV"}</h2>
          {openJob ? null : currentBaseline && <span>Updated {formatRelativeAge(Math.min(new Date(currentBaseline.created_at).getTime(), Date.now()))}</span>}
        </header>
        <button
          type="button"
          className="tm-mcv-preview-button"
          onClick={() => setMode("export")}
          aria-label={openJob ? "Open tailored CV preview and export" : "Open Main CV preview and export"}
        >
          <MobileDocumentPreview
            cv={cv}
            contact={contact}
            hidden={hiddenSet}
            sectionOrder={openJob?.sectionOrder}
            company={openJob?.company || undefined}
            footerMarkHidden={footerMarkHidden}
          />
        </button>
        {openJob ? (
          <MobileTailorMentor
            token={token}
            cv={cv}
            profile={profile}
            allVersions={allVersions}
            job={openJob}
            primary={primaryStep === "tailor"}
            onTailoredStateChange={setTailored}
          />
        ) : null}
        <div className="tm-mcv-hub-actions">
          <Button
            type="button"
            variant={openJob ? "outline" : "solid"}
            size="lg"
            onClick={() => openEditor()}
          >
            <Icon name="edit" /> Edit CV
          </Button>
          <Button
            type="button"
            variant={primaryStep === "export" ? "solid" : "outline"}
            size="lg"
            onClick={() => setMode("export")}
          >
            <Icon name="download" /> Export
          </Button>
        </div>
        {hasApplyUrl ? (
          <Button
            variant={primaryStep === "apply" ? "solid" : "outline"}
            size="lg"
            className="tm-mcv-apply"
            render={
              <a
                {...applyLinkAttrs(capture.target)}
                onClick={capture.onApply}
              />
            }
          >
            {capture.target.kind === "direct" ? "↗ " : ""}{capture.target.actionLabel}
          </Button>
        ) : null}
        {openJob ? <ApplyCapturePrompt capture={capture} /> : null}
      </section>

      {openJob ? null : <CVRewriteCard token={token} />}
      {openJob ? null : <PackOffer token={token} />}
      {openJob ? null : <LinkedInCheckCard token={token} />}

      <Dialog open={moreOpen} onOpenChange={setMoreOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Main CV actions</DialogTitle>
            <DialogDescription>Replacing creates a new Main CV. Existing tailored CVs remain in your library.</DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => setMoreOpen(false)}>Cancel</Button>
            <Button type="button" variant="outline" onClick={() => { setMoreOpen(false); setHistoryOpen(true) }}><Icon name="history" /> Version history</Button>
            <Button type="button" onClick={() => { setMoreOpen(false); onReplaceCV() }}><Icon name="upload" /> Replace Main CV</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
      <MobileCVHistory token={token} open={historyOpen} onOpenChange={setHistoryOpen} />
    </div>
  )
}
