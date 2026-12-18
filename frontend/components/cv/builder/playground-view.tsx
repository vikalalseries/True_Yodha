/**
 * PlaygroundView — per-job CV tailoring, on the shared workstation shell.
 *
 * The layout, the triage state and the four visual ranks live in
 * WorkstationShell (hierarchy redesign, handoff 2a). This file supplies only
 * what is job-specific: the header and its two actions, the writes (a rewrite
 * makes a new Main-CV baseline; a hide toggles this job's projection), the
 * Skills lane (Lane C jd_coverage), and Tailor with Mentor.
 *
 * Two header actions, not one: Download is the primary — it is what the user
 * came for and it cannot misfire — and Apply is the ghost beside it, because it
 * opens an external page and arms the apply-capture prompt. Once the downloaded
 * file matches the sheet, Apply takes the accent: it is the next step. The named door
 * Tailor with Mentor sits on this header too (one verb, cost on that control).
 * The raw JD now opens from the job line itself; the pane toolbar belongs to
 * EDIT/SHEET and the page-fill meter.
 */
"use client"

import { useEffect, useMemo, useRef, useState } from "react"
import { useRouter } from "next/navigation"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import type { CVStructured, CVVersion, UserProfile } from "@/lib/api"
import { cv as cvApi, emitLoopStep, jobs as jobsApi, users } from "@/lib/api"
import dynamic from "next/dynamic"
import { Button } from "@/components/ui/button"
import "./tailor-weave.css"

const GapSession = dynamic(() => import("./gap-session").then((m) => m.GapSession))
const TailorWeave = dynamic(() => import("./tailor-weave").then((m) => m.TailorWeave))
import { TrimConfirm } from "./trim-confirm"
import { PlaygroundHeader } from "./playground-header"
import { PdfPage, type PdfPageContact } from "./pdf-page"
import { CoveragePanel } from "./coverage-panel"
import { WorkstationShell } from "./workstation-shell"
import { runAtsChecks } from "./ats-checks"
import { useCvDiagnosis } from "./use-cv-diagnosis"
import { identityLines } from "./cv-identity-lines"
import { rewriteFetcher } from "./rewrite-fetchers"
import { hasHideableBullets } from "@/lib/cv/page-fill"
import { useMeasuredPageFill } from "@/lib/cv/use-measured-page-fill"
import { exportSheetPdf } from "@/lib/cv/sheet-pdf"
import { rememberFilingResume } from "@/lib/jobs/filing-resume"
import { printCvPage } from "@/lib/cv/print-cv"
import { masterFilename } from "@/lib/cv/download-master"
import { addBulletToRole, replaceLineText, roleRefAt } from "@/lib/cv/line-edit"
import { DEFAULT_TEMPLATE, isCVTemplate, type CVTemplate } from "@/lib/cv/templates"
import { buildShowcaseItems } from "@/lib/cv/weave-showcase"
import { tailorLabel } from "@/lib/cv/tailor-order"
import { hasCvContent, latestBaseline } from "@/lib/cv/durable-answer"
import { usePlaygroundModel } from "./use-playground-model"
import { useTailorLanding } from "./use-tailor-landing"
import { useDismissedFixes } from "./use-dismissed-fixes"
import type { V2Fix } from "./fix-model"
import { dataKeys, invalidateScoreMapData } from "@/lib/domain-data"
import type { CVPlaygroundState } from "@/lib/hooks/use-cv-playground"
import { DetailDrawer } from "@/components/jobs/detail-drawer"
import { DetailHeader } from "@/components/jobs/detail-header"
import { useApplyCapture } from "@/components/jobs/use-apply-capture"
import { useSectionTitles } from "@/components/cv/section-titles-provider"
import { useLoopStepOnce } from "@/lib/hooks/use-loop-step-once"
import { ApplyCapturePrompt } from "@/components/jobs/apply-capture-prompt"
import { similarRolesHref } from "@/lib/jobs/similar-roles"
import { applyRoleMove, remapRoleHiddenIids } from "./cv-pointer-order"
import { primaryLocation } from "@/lib/career-target"
import { previousVersionTextFor, type CvScreensJobContext } from "@/lib/cv/screens"

/** Last-picked export template, shared with the master export surface. */
function readTemplatePref(): CVTemplate {
  try {
    const saved = localStorage.getItem("myro-cv-template-v1")
    if (isCVTemplate(saved)) return saved
  } catch { /* storage blocked */ }
  return DEFAULT_TEMPLATE
}

interface PlaygroundViewProps {
  token: string
  jobId: string
  playground: CVPlaygroundState
  cv: CVStructured
  profile: UserProfile | null
  onBackToBaseline: () => void
  externalError?: string | null
  /** Practice handoff opens Tailor Order landing — not always the weave overlay. */
  mentorRequested?: boolean
  /** `?gaps=1[&focus=…]` from a Preparation room's step 1 (ONE_PREP P6). */
  gapsRequested?: { focus: string | null } | null
}

export function PlaygroundView({
  token, jobId, playground, cv, profile,
  onBackToBaseline, externalError, mentorRequested = false, gapsRequested = null,
}: PlaygroundViewProps) {
  const {
    selectedVersion, hiddenItems, toggleItem, autosaving, autosaved,
    sectionOrder, setSectionOrder, patchJobCv, patchJobCvPending,
    versionsLoading, versionsError, allVersions,
  } = playground
  const router = useRouter()
  const queryClient = useQueryClient()
  const [jdOpen, setJdOpen] = useState(false)
  const [exportConfirm, setExportConfirm] = useState(false)
  const [pdfBusy, setPdfBusy] = useState(false)
  const [sessionSurfaced, setSessionSurfaced] = useState(0)
  const [portalOpened, setPortalOpened] = useState(false)
  const [copiedKey, setCopiedKey] = useState<"id" | "title" | null>(null)
  const [template, setTemplate] = useState<CVTemplate>(DEFAULT_TEMPLATE)
  useEffect(() => { setTemplate(readTemplatePref()) }, [])
  useEffect(() => { setSessionSurfaced(0); setPortalOpened(false) }, [jobId])
  // Arriving here for a job is a core-loop step no other table records: before
  // 2026-09-28 nobody could say whether people reached the editor and stopped,
  // or never came.
  useLoopStepOnce(token, "editor_opened", jobId, "cv")
  const [railRequest, setRailRequest] = useState<{ tab: "fixes" | "skills"; n: number } | null>(null)
  const sheetWrapRef = useRef<HTMLDivElement>(null)
  const pendingTemplateRef = useRef<CVTemplate>(DEFAULT_TEMPLATE)
  const measureWatch = JSON.stringify({
    template,
    sectionOrder,
    hidden: [...hiddenItems].sort(),
    cv,
  })
  const pageFill = useMeasuredPageFill(sheetWrapRef, measureWatch)

  const { dismissed, dismiss } = useDismissedFixes(`job:${jobId}`)

  // The ATS filename check tests machine-readability of the slug, and every
  // segment of the real download name is slugged the same way — so the name
  // alone is a faithful stand-in, and it does not drag the job title into the
  // diagnosis inputs (which would re-scan the CV when the job header loads).
  const atsChecks = useMemo(
    () => runAtsChecks(cv, profile, masterFilename(cv.contact?.name ?? profile?.full_name ?? null)),
    [cv, profile],
  )
  const m = usePlaygroundModel(token, jobId, cv, profile, hiddenItems, {})
  const previousVersionText = useMemo(
    () => previousVersionTextFor(allVersions, selectedVersion?.id, jobId),
    [allVersions, selectedVersion?.id, jobId],
  )
  const jobContext = useMemo<CvScreensJobContext>(
    () => ({
      jobCity:
        m.application?.location_city ??
        m.application?.location ??
        m.job.location_city ??
        m.job.location ??
        null,
      locationMode:
        m.application?.location_mode ??
        m.application?.work_mode ??
        m.job.location_mode ??
        null,
      coverageRows: m.coverageQuery.data?.requirements,
    }),
    [
      m.application?.location_city,
      m.application?.location,
      m.application?.location_mode,
      m.application?.work_mode,
      m.job.location_city,
      m.job.location,
      m.job.location_mode,
      m.coverageQuery.data?.requirements,
    ],
  )
  // ONE scan of the CV per change, shared by the score model and the shell.
  const diagnosis = useCvDiagnosis({
    cv,
    hidden: hiddenItems,
    atsChecks,
    dismissed,
    previousVersionText,
    job: jobContext,
  })
  // The asks-proved count when this job's page first read it. The header shows
  // what this visit added; a new job starts its own floor.
  const [provedFloor, setProvedFloor] = useState<{ jobId: string; proved: number } | null>(null)
  useEffect(() => {
    if (m.proof && provedFloor?.jobId !== jobId) setProvedFloor({ jobId, proved: m.proof.proved })
  }, [m.proof, provedFloor, jobId])
  const provedGain = m.proof && provedFloor?.jobId === jobId
    ? Math.max(0, m.proof.proved - provedFloor.proved)
    : 0
  // Same query key as every other skills reader — one cache entry, no refetch.
  const userSkillsQuery = useQuery({
    queryKey: dataKeys.userSkills(),
    queryFn: () => users.mySkills(token),
    staleTime: 5 * 60 * 1000,
  })
  const coverageQuery = m.coverageQuery

  const pdfContact = useMemo<PdfPageContact>(() => ({
    name: cv.contact?.name?.trim() || profile?.full_name?.trim() || "Your name",
    title: cv.contact?.title?.trim() || cv.experience[0]?.role || "",
    location: cv.contact?.location?.trim() || primaryLocation(profile),
    email: cv.contact?.email?.trim() || profile?.email || "",
    phone: cv.contact?.phone?.trim() || "",
    linkedin: cv.contact?.linkedin?.trim() || profile?.linkedin_url || "",
  }), [cv, profile])
  // The sheet as PdfPage draws it, from exactly its inputs. A download records
  // this key; while the sheet still matches, the file in hand IS this CV and
  // the next step is Apply. An edit after the download hands the accent back
  // to Download, so nobody applies with a file that lacks their last change.
  const sectionTitles = useSectionTitles()
  const sheetKey = useMemo(() => JSON.stringify([
    cv, Array.from(hiddenItems).sort(), sectionOrder, sectionTitles, pdfContact, m.company,
    selectedVersion?.footer_mark_hidden ?? false,
  ]), [cv, hiddenItems, sectionOrder, sectionTitles, pdfContact, m.company, selectedVersion?.footer_mark_hidden])
  const [downloadedSheet, setDownloadedSheet] = useState<string | null>(null)
  const pdfFilename = useMemo(() => {
    const slug = (s: string | null | undefined) =>
      (s ?? "").toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_|_$/g, "")
    const parts = [slug(pdfContact.name) || "myro_cv", slug(m.company), slug(m.jobTitle)].filter(Boolean)
    return `${parts.join("__")}.pdf`
  }, [pdfContact.name, m.company, m.jobTitle])


  const sourceUrl = m.sourceUrl
  const capture = useApplyCapture({
    token,
    job: {
      job_id: jobId,
      source_url: sourceUrl || null,
      company: m.company || null,
      listing_venue: m.listingVenue,
      listing_confidence: m.listingConfidence,
    },
    surface: "other",
    intentSurface: "cv_playground",
    onSubmitted: recordSubmittedCv,
    onFindSimilar: () => router.push(similarRolesHref(m.application?.role_domain)),
  })
  const applyHref = capture.target.url ?? ""

  function copyPortalField(kind: "id" | "title", value: string) {
    if (!value || typeof navigator === "undefined" || !navigator.clipboard) return
    void navigator.clipboard.writeText(value).then(() => {
      setCopiedKey(kind)
      setTimeout(() => setCopiedKey(prev => (prev === kind ? null : prev)), 1800)
    }).catch(() => {})
  }


  function invalidateCV() {
    queryClient.invalidateQueries({ queryKey: dataKeys.cvVersions(jobId) })
    queryClient.invalidateQueries({ queryKey: dataKeys.cvVersions(null) })
    invalidateScoreMapData(queryClient)
    queryClient.invalidateQueries({ queryKey: ["cv-gap-plan", jobId] })
  }

  // Content write-through. Education, certifications and a blank summary are
  // master-owned but they are CONTENT, not identity, so `add ›` fills them from
  // whichever surface the user is on (locked 2026-08-25). Reads the freshest
  // structured CV from cache so rapid edits don't stack on a stale base.
  const patchMaster = useMutation({
    mutationFn: (mut: (draft: CVStructured) => CVStructured) => {
      const cached = queryClient.getQueryData<{ versions: CVVersion[] }>(dataKeys.cvVersions(null))
      const fromCache = latestBaseline(cached?.versions)?.cv_structured
      const base = hasCvContent(fromCache) ? fromCache : cv
      return cvApi.saveMaster(token, mut(structuredClone(base)))
    },
    onSuccess: invalidateCV,
  })

  // A REWORD is written for this JD, so it lands on this job's working draft and
  // nowhere else — master phrasing that carries one job's language rides into
  // every other tailored copy (CV Weave lock L3, the Oracle defect). The text is
  // still mirrored into the reservoir as an alternate phrasing, because a reword
  // is often where the user remembers real work.
  function editJobLine(oldText: string, newText: string) {
    patchJobCv(
      d => replaceLineText(d, oldText, newText) ?? d,
      { old_text: oldText, new_text: newText },
    )
  }

  function applyRewrite({ oldText, newText }: { fix: V2Fix | null; oldText: string; newText: string }) {
    editJobLine(oldText, newText)
  }

  // NEW MATERIAL is true anywhere: it lands on this job's paper (so the user sees
  // the thing they just remembered) AND on the living master (so the next job
  // starts with it). Only the JD-shaped wording is job-scoped.
  function patchBoth(mut: (draft: CVStructured) => CVStructured) {
    patchJobCv(mut)
    patchMaster.mutate(mut)
  }

  function openOfficialOpening() {
    if (!applyHref) return
    setPortalOpened(true)
    capture.open()
  }

  async function recordSubmittedCv() {
    // Only the user's explicit "Yes" freezes a submission artifact. Opening an
    // external page is an attempt, never proof that this CV was submitted.
    await cvApi.applySnapshot(token, {
      job_id: jobId,
      cv_snapshot: {
        text: m.visibleText, title: m.jobTitle, company: m.company,
        match: m.application?.match_score ?? null,
        asks_proved: m.proof?.proved ?? null, asks: m.proof?.total ?? null,
        bullets: m.visibleCount, words: m.wordCount,
        structured: cv, hidden: Array.from(hiddenItems),
      },
      cv_version_id: selectedVersion?.id ?? null,
      applied_url: applyHref,
    }).catch(() => {})
    cvApi.versions.promoteMaster(token, Array.from(hiddenItems))
      .then(() => queryClient.invalidateQueries({ queryKey: dataKeys.cvVersions(null) }))
      .catch(() => {})
  }

  // WYSIWYG download in place (ADR-0020): serialize the SAME visible PdfPage and
  // let server Chromium render it, so the sheet the user sees is the artifact.
  async function downloadInPlace(template: CVTemplate = pendingTemplateRef.current) {
    if (pdfBusy) return
    const sheet = sheetWrapRef.current?.querySelector<HTMLElement>(".cvb-pdf-page")
    if (!sheet) { printCvPage(pdfFilename); return }
    const el = template === sheet.getAttribute("data-cv-template")
      ? sheet
      : (() => {
          const clone = sheet.cloneNode(true) as HTMLElement
          clone.setAttribute("data-cv-template", template)
          return clone
        })()
    const exported = sheetKey
    setPdfBusy(true)
    try {
      const blob = await exportSheetPdf(token, el, pdfFilename)
      void rememberFilingResume(token, jobId, blob, pdfFilename)
      emitLoopStep(token, "downloaded", jobId, "pdf")
      setDownloadedSheet(exported)
      try { localStorage.setItem("myro-cv-template-v1", template) } catch { /* storage blocked */ }
    } catch {
      // The browser's print dialog can still be cancelled, so it is its own surface.
      printCvPage(pdfFilename)
      emitLoopStep(token, "downloaded", jobId, "print")
      setDownloadedSheet(exported)
    } finally {
      setPdfBusy(false)
    }
  }

  function requestDownload(next?: CVTemplate) {
    if (pdfBusy) return
    const chosen = next ?? readTemplatePref()
    pendingTemplateRef.current = chosen
    setTemplate(chosen)
    void downloadInPlace(chosen)
  }

  const editableJobMeta = jobId.startsWith("ext_")
  const saveJobMeta = useMutation({
    mutationFn: (v: { title: string; company: string }) => jobsApi.updateImportedDetails(token, jobId, v),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: dataKeys.jobPath(jobId) })
      queryClient.invalidateQueries({ queryKey: dataKeys.skillGap(jobId) })
      queryClient.invalidateQueries({ queryKey: ["jd-coverage", jobId] })
    },
  })

  const gapCount = coverageQuery.data
    ? coverageQuery.data.weak + coverageQuery.data.gap
    : null
  const tailor = useTailorLanding({
    token,
    jobId,
    closableGaps: gapCount,
    mentorRequested,
    gapsRequested,
  })
  // A job document is a cv_versions row for this job. Until that read settles,
  // the session does not guess.
  const firstLanding = versionsLoading
    ? null
    : versionsError
      ? false
      : !allVersions.some(v => v.job_id === jobId)

  const activeSectionCount = useMemo(
    () => buildShowcaseItems(cv, hiddenItems).filter(i => i.selected).length,
    [cv, hiddenItems],
  )
  const leadDone = tailor.tailored || gapCount === 0 || sessionSurfaced > 0
  const sheetDownloaded = downloadedSheet === sheetKey

  const header = (
    <>
      <PlaygroundHeader
        jobTitle={m.jobTitle}
        company={m.company}
        reqCount={m.reqCount}
        proof={m.proof}
        delta={provedGain}
        canApply
        leadLabel={tailor.showLead ? tailorLabel(leadDone, activeSectionCount) : undefined}
        leadDone={leadDone}
        onLead={tailor.showLead ? tailor.onHeader : undefined}
        primaryLabel={pdfBusy ? "Preparing…" : sheetDownloaded ? "✓ Downloaded" : "Download CV"}
        activeTemplate={template}
        applyHint="Download this CV (or click ▾ to choose template)"
        secondaryLabel={capture.target.actionLabel ?? "Apply"}
        onSecondary={openOfficialOpening}
        secondaryDisabled={!applyHref}
        secondaryHint={
          !applyHref
            ? "No application link yet"
            : capture.target.kind === "hosted"
              ? "Apply here"
              : `Open ${m.company || "company"} careers`
        }
        secondaryLeads={downloadedSheet === sheetKey && !!applyHref}
        saveState={autosaving ? "Saving…" : autosaved ? "Saved" : ""}
        onBack={onBackToBaseline}
        onReqPill={() => setRailRequest(p => ({ tab: "skills", n: (p?.n ?? 0) + 1 }))}
        onApply={() => requestDownload()}
        onDownload={requestDownload}
        onJobLine={m.jdText ? () => setJdOpen(true) : undefined}
        onSaveJobMeta={editableJobMeta ? (async v => { await saveJobMeta.mutateAsync(v) }) : undefined}
      />
      <ApplyCapturePrompt
        capture={capture}
        copyJob={{ jobId, jobTitle: m.jobTitle, company: m.company }}
      />
      {portalOpened && capture.state === "idle" && (
        <div className="cvb-portal-copybar" role="status">
          <span className="cvb-portal-copybar-label">
            Opened {m.company || "careers"} in a new tab — need to search the role there?
          </span>
          <div className="cvb-portal-copybar-actions">
            {m.jobTitle && (
              <Button
                variant="outline"
                size="sm"
                onClick={() => copyPortalField("title", m.jobTitle)}
              >
                {copiedKey === "title" ? "✓ Copied title" : `Copy "${m.jobTitle}"`}
              </Button>
            )}
            {!jobId.startsWith("ext_") && (
              <Button
                variant="neutral"
                size="sm"
                className="mono"
                onClick={() => copyPortalField("id", jobId)}
              >
                {copiedKey === "id" ? "✓ Copied Job ID" : `Copy ID: ${jobId}`}
              </Button>
            )}
          </div>
        </div>
      )}
      {externalError && <div className="cvb-pgc-err" role="alert">{externalError}</div>}
    </>
  )

  return (
    <>
      <WorkstationShell
        header={header}
        railLabel="Fixes and job fit"
        requestRailTab={railRequest}
        cv={cv}
        identity={identityLines(cv, profile)}
        hidden={hiddenItems}
        targeted
        atsChecks={atsChecks}
        pageFill={pageFill}
        lineCount={m.visibleCount}
        wordCount={m.wordCount}
        diagnosis={diagnosis}
        onDismissFix={f => dismiss(f.id)}
        applying={patchJobCvPending || patchMaster.isPending}
        makeFetcher={(bullet, fix) =>
          rewriteFetcher.authed(token, bullet, { role: m.jobTitle, fix, quantifyOnly: fix?.kind === "Quantify", jobId })}
        onApplyRewrite={applyRewrite}
        onEditLine={editJobLine}
        onToggleHidden={toggleItem}
        onFitToOnePage={
          pageFill.measured && !pageFill.fits && hasHideableBullets(cv, hiddenItems)
            ? () => setExportConfirm(true)
            : undefined
        }
        userSkills={userSkillsQuery.data}
        onPatch={patchBoth}
        onReorderRoles={(from, to) => {
          const nextHidden = remapRoleHiddenIids(hiddenItems, cv.experience, from, to)
          for (const id of hiddenItems) if (!nextHidden.has(id)) toggleItem(id)
          for (const id of nextHidden) if (!hiddenItems.has(id)) toggleItem(id)
          patchJobCv(d => applyRoleMove(d, from, to))
        }}
        sectionOrder={sectionOrder}
        onSectionOrder={setSectionOrder}
        onAddBullet={(roleIndex, text) => {
          // Resolve the role by identity: a paper reorder moves roles on the job
          // draft only, so the draft's index is not the master's index.
          const ref = roleRefAt(cv, roleIndex)
          if (!ref) return
          patchBoth(d => addBulletToRole(d, ref, text))
        }}
        skillsLabel={gapCount == null ? "Skills" : `Skills · ${gapCount} gaps`}
        skillsPane={
          <CoveragePanel
            coverage={coverageQuery.data}
            loading={coverageQuery.isLoading}
            error={coverageQuery.isError}
            onOpenGaps={tailor.openGapsMap}
            onRetry={() => void coverageQuery.refetch()}
          />
        }
        sheet={
          <div className="cvb-scope">
            <PdfPage
              cv={cv}
              hidden={hiddenItems}
              sectionOrder={sectionOrder}
              contact={pdfContact}
              company={m.company || undefined}
              template={template}
              footerMarkHidden={selectedVersion?.footer_mark_hidden ?? false}
            />
          </div>
        }
      />

      {exportConfirm && (
        <TrimConfirm
          sheet={sheetWrapRef.current?.querySelector<HTMLElement>(".cvb-pdf-page") ?? null}
          toggleItem={toggleItem}
          onClose={() => setExportConfirm(false)}
        />
      )}

      <DetailDrawer
        open={jdOpen}
        onClose={() => setJdOpen(false)}
        ariaLabel="Job description"
        header={<DetailHeader title={m.jobTitle} company={m.company} onClose={() => setJdOpen(false)} />}
      >
        {m.jdSource ? <p className="cvb-pgc-jd-source">{m.jdSource}</p> : null}
        <div className="cvb-pgc-jd-drawer-body">{m.jdText}</div>
      </DetailDrawer>

      {/* Free, per-gap, and the only path that reaches practice and claims a
          proven level onto the CV. A surfacing writes a new Main-CV baseline,
          so the score, the coverage map and the version list all re-read. */}
      {tailor.overlay === "gaps" && (
        <GapSession
          token={token}
          jobId={jobId}
          proof={m.proof}
          jdText={m.jdText}
          company={m.company}
          jobTitle={m.jobTitle}
          focusRequirement={tailor.focusGap}
          firstLanding={firstLanding}
          onNothingToWalk={tailor.openWeave}
          onApplied={surfaced => {
            if (surfaced) {
              setSessionSurfaced(n => n + 1)
              patchJobCv(d => replaceLineText(d, surfaced.oldText, surfaced.newText) ?? d)
            }
            void coverageQuery.refetch()
            queryClient.invalidateQueries({ queryKey: dataKeys.cvVersions(jobId) })
            queryClient.invalidateQueries({ queryKey: dataKeys.cvVersions(null) })
            queryClient.invalidateQueries({ queryKey: dataKeys.applications() })
            queryClient.invalidateQueries({ queryKey: dataKeys.prepLadder() })
          }}
          onClose={tailor.close}
        />
      )}

      {tailor.overlay === "weave" && (
        <TailorWeave
          token={token}
          jobId={jobId}
          company={m.company}
          jobTitle={m.jobTitle}
          jdText={m.jdText}
          cv={cv}
          hiddenItems={hiddenItems}
          onSetItemsHidden={playground.setItemsHidden}
          loomRoles={cv.experience.map(e => e.company || e.role).filter(Boolean)}
          coverageSettled={coverageQuery.isSuccess}
          coverageFailed={coverageQuery.isError}
          recoordinate={tailor.recoordinate}
          currentSummary={cv.summary ?? ""}
          currentSkillsLine={cv.skills_line ?? ""}
          onRetryCoverage={() => void coverageQuery.refetch()}
          onApplied={versionId => {
            playground.selectVersion(versionId)
            queryClient.invalidateQueries({ queryKey: dataKeys.cvVersions(jobId) })
            queryClient.invalidateQueries({ queryKey: dataKeys.cvVersions(null) })
            tailor.refresh()
          }}
          onClose={tailor.close}
        />
      )}

      {/* Hidden canonical artifact: the SAME PdfPage the SHEET tab renders,
          serialized for the server Chromium render, mirroring the live
          projection so the download is exactly what was on screen. */}
      <div ref={sheetWrapRef} hidden aria-hidden="true">
        <PdfPage
          cv={cv}
          hidden={hiddenItems}
          sectionOrder={sectionOrder}
          contact={pdfContact}
          company={m.company || undefined}
          template={template}
          footerMarkHidden={selectedVersion?.footer_mark_hidden ?? false}
        />
      </div>
    </>
  )
}
