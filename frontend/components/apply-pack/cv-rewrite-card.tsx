"use client"

/**
 * Master CV Rewrite & 3-Month Continuous CV Support card.
 *
 * Mounted on /apply-pack (for cold LinkedIn Services CV writing leads and
 * returning buyers) and on /cv (right beside PackOffer & LinkedInCheckCard so
 * the delivery email link `/cv?view=cv#cv-support` lands straight on their
 * rewritten CV, reviewer note, download, and follow-up request form).
 *
 * Uses existing <Button> primitives and semantic --tm-* tokens only.
 */

import { useState } from "react"
import Link from "next/link"
import { useQuery, useQueryClient } from "@tanstack/react-query"
import { CheckCircle2, Download, RefreshCw, Upload } from "lucide-react"

import { CallContact } from "@/components/apply-pack/call-contact"
import { heldCheck, useHumanChecks } from "@/components/apply-pack/use-human-checks"
import { Button } from "@/components/ui/button"
import { cv, humanChecks, uploadCV, type HumanCheck } from "@/lib/api"
import { dataKeys } from "@/lib/domain-data"
import { formatDate, formatDateTime } from "@/lib/format"
import "./apply-pack.css"

function triggerBlobDownload(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob)
  const a = document.createElement("a")
  a.href = url
  a.download = filename
  document.body.appendChild(a)
  a.click()
  a.remove()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

function isSupportActive(check: HumanCheck): boolean {
  if (check.landed_at) return false
  if (!check.support_until) return true
  const end = Date.parse(check.support_until)
  return Number.isNaN(end) || end >= Date.now()
}

export function CVRewriteCard({
  token,
  showAltLinks = true,
}: {
  token: string
  /** Show quiet links to use a held check on a specific saved job or LinkedIn. */
  showAltLinks?: boolean
}) {
  const queryClient = useQueryClient()
  const checksQ = useHumanChecks(token)
  const versionsQ = useQuery({
    queryKey: ["cv-versions", "rewrite-check"],
    queryFn: () => cv.versions.list(token),
    enabled: !!token,
    staleTime: 60 * 1000,
  })

  const [targetRole, setTargetRole] = useState("")
  const [brief, setBrief] = useState("")
  const [whatsapp, setWhatsapp] = useState("")
  const [uploading, setUploading] = useState(false)
  const [uploadNote, setUploadNote] = useState<string | null>(null)
  const [busy, setBusy] = useState<"submit" | "download" | "followup" | "landed" | null>(null)
  const [followupOpen, setFollowupOpen] = useState(false)
  const [followupBrief, setFollowupBrief] = useState("")
  const [followupRole, setFollowupRole] = useState("")
  const [followupWhatsapp, setFollowupWhatsapp] = useState("")
  const [error, setError] = useState<string | null>(null)

  if (checksQ.isLoading) return null
  const checks = checksQ.data ?? []
  const active =
    checks.find((c) => c.kind === "cv_rewrite") ??
    checks.find((c) => c.kind === "cv_job") ??
    null
  const held = heldCheck(checks)

  if (!active && !held) return null

  const hasBaselineCV = (versionsQ.data?.versions ?? []).some((v) => v.kind === "baseline_upload")

  async function handleFileUpload(file: File | undefined) {
    if (!file) return
    setUploading(true)
    setError(null)
    setUploadNote(null)
    try {
      await uploadCV(token, file)
      await queryClient.invalidateQueries({ queryKey: ["cv-versions"] })
      setUploadNote(`Uploaded ${file.name} — ready for your reviewer.`)
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not upload that file. You can still submit your notes below.")
    } finally {
      setUploading(false)
    }
  }

  async function submitIntake(e: React.FormEvent) {
    e.preventDefault()
    if (!held) return
    if (!targetRole.trim() || !whatsapp.trim()) {
      setError("Add your target role and WhatsApp number.")
      return
    }
    setBusy("submit")
    setError(null)
    try {
      await humanChecks.useOnCVRewrite(token, held.id, {
        target_role: targetRole.trim(),
        brief: brief.trim() || undefined,
        whatsapp: whatsapp.trim(),
      })
      await queryClient.invalidateQueries({ queryKey: dataKeys.humanChecks() })
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not queue your CV rewrite. Try again.")
    } finally {
      setBusy(null)
    }
  }

  async function downloadDelivered(check: HumanCheck) {
    setBusy("download")
    setError(null)
    try {
      const { blob, filename } = await humanChecks.downloadFile(
        token,
        check.id,
        check.delivered_file_name ?? "rewritten-cv.pdf",
      )
      triggerBlobDownload(blob, filename)
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not download the file. Try again.")
    } finally {
      setBusy(null)
    }
  }

  async function submitFollowup(e: React.FormEvent, check: HumanCheck) {
    e.preventDefault()
    if (!followupBrief.trim()) {
      setError("Tell your reviewer what you want updated on your CV.")
      return
    }
    setBusy("followup")
    setError(null)
    try {
      await humanChecks.requestFollowup(token, check.id, {
        brief: followupBrief.trim(),
        target_role: followupRole.trim() || undefined,
        whatsapp: followupWhatsapp.trim() || undefined,
      })
      setFollowupOpen(false)
      setFollowupBrief("")
      setFollowupRole("")
      setFollowupWhatsapp("")
      await queryClient.invalidateQueries({ queryKey: dataKeys.humanChecks() })
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not request an update. Try again.")
    } finally {
      setBusy(null)
    }
  }

  async function handleMarkLanded(check: HumanCheck) {
    setBusy("landed")
    setError(null)
    try {
      await humanChecks.markLanded(token, check.id)
      await queryClient.invalidateQueries({ queryKey: dataKeys.humanChecks() })
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not update status. Try again.")
    } finally {
      setBusy(null)
    }
  }

  if (active) {
    const canFollowup = active.status === "delivered" && isSupportActive(active)
    const supportLabel = active.landed_at
      ? `Job landed · ${formatDate(active.landed_at, "short")}`
      : active.support_until
        ? `Continuous CV support until ${formatDate(active.support_until, "short")}`
        : "3-month continuous CV support"

    return (
      <section id="cv-support" className="hc-card" aria-label="Your CV support">
        <div className="hc-card-head">
          <h2 className="hc-card-title">
            {active.status === "delivered"
              ? `CV reviewed by ${active.reviewer_name ?? "your reviewer"}`
              : active.status === "in_review"
                ? "Your CV is in review"
                : "Your CV rewrite is queued"}
          </h2>
          <span className="hc-card-meta">
            {active.status === "delivered"
              ? supportLabel
              : `Due ${formatDateTime(active.due_at ?? "")}`}
          </span>
        </div>

        {active.target_role ? (
          <p className="hc-card-meta">
            Target role: {active.target_role}
            {active.revision_count > 0 ? ` · Pass ${active.revision_count}` : ""}
          </p>
        ) : null}

        {active.note ? <p className="hc-card-note">{active.note}</p> : null}

        {active.status !== "delivered" ? (
          <p className="hc-card-note">
            Your reviewer is working on your CV and will return it within 24 hours, then book your 30-minute WhatsApp call.
          </p>
        ) : null}

        {(active.has_delivered_file || active.reviewed_cv_version_id) ? (
          <div className="cvr-actions">
            {active.has_delivered_file ? (
              <Button
                size="sm"
                onClick={() => void downloadDelivered(active)}
                loading={busy === "download"}
              >
                <Download size={14} aria-hidden="true" />
                {busy === "download"
                  ? "Downloading…"
                  : `Download ${active.delivered_file_name ?? "rewritten CV"}`}
              </Button>
            ) : null}
            {active.reviewed_cv_version_id ? (
              <Link className="tm-link" href="/cv?view=cv">
                Open updated CV in Myro
              </Link>
            ) : null}
          </div>
        ) : null}

        <CallContact token={token} check={active} />

        {canFollowup ? (
          <div className="cvr-quarter">
            <div className="cvr-actions">
              <Button
                size="sm"
                variant="outline"
                onClick={() => {
                  setFollowupOpen((open) => !open)
                  setError(null)
                }}
              >
                <RefreshCw size={14} aria-hidden="true" />
                {followupOpen ? "Close update form" : "Request a CV update"}
              </Button>
              <Button
                size="sm"
                variant="ghost"
                onClick={() => void handleMarkLanded(active)}
                loading={busy === "landed"}
              >
                <CheckCircle2 size={14} aria-hidden="true" />
                {busy === "landed" ? "Saving…" : "I landed the job"}
              </Button>
            </div>

            {followupOpen ? (
              <form className="cvr-form" onSubmit={(e) => void submitFollowup(e, active)}>
                <label className="cvr-field">
                  <span>What changed or what role are you applying to next?</span>
                  <textarea
                    className="tm-input cvr-area"
                    rows={3}
                    placeholder="e.g. Shortlisted for Product Analyst at Swiggy — want to highlight my SQL project and tighten summary."
                    value={followupBrief}
                    onChange={(e) => setFollowupBrief(e.target.value)}
                    required
                  />
                </label>
                <div className="cvr-row-2">
                  <label className="cvr-field">
                    <span>Updated target role (optional)</span>
                    <input
                      className="tm-input"
                      placeholder={active.target_role ?? "Same target role"}
                      value={followupRole}
                      onChange={(e) => setFollowupRole(e.target.value)}
                    />
                  </label>
                  {!active.has_contact ? (
                    <label className="cvr-field">
                      <span>WhatsApp (optional)</span>
                      <input
                        className="tm-input"
                        inputMode="tel"
                        placeholder="98765 43210"
                        value={followupWhatsapp}
                        onChange={(e) => setFollowupWhatsapp(e.target.value)}
                      />
                    </label>
                  ) : null}
                </div>
                <div className="cvr-actions">
                  <Button type="submit" size="sm" loading={busy === "followup"}>
                    {busy === "followup" ? "Sending…" : "Send update request"}
                  </Button>
                </div>
              </form>
            ) : null}
          </div>
        ) : null}

        {error ? <p className="ap-buy-error" role="status">{error}</p> : null}
      </section>
    )
  }

  return (
    <section id="cv-support" className="hc-card" aria-label="Start your CV rewrite">
      <div className="hc-card-head">
        <h2 className="hc-card-title">Start your CV rewrite</h2>
        <span className="hc-card-meta">3 months continuous support · back in 24h</span>
      </div>
      <p className="hc-card-note">
        Share your target role and WhatsApp so Shivam can rewrite your CV and support your updates for the next 3 months until you land a job.
      </p>

      <div className="cvr-upload-box">
        <span className="hc-card-meta">
          {hasBaselineCV
            ? "Your uploaded CV is on file for your reviewer. Upload a newer PDF/DOCX anytime:"
            : "Upload your current CV (PDF/DOCX) — or skip if you want us to write from your notes below:"}
        </span>
        <label className="cvr-upload-trigger">
          <Upload size={14} aria-hidden="true" />
          <span>{uploading ? "Uploading CV…" : hasBaselineCV ? "Replace CV file" : "Upload current CV"}</span>
          <input
            type="file"
            accept=".pdf,.docx,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            disabled={uploading}
            onChange={(e) => void handleFileUpload(e.target.files?.[0])}
          />
        </label>
        {uploadNote ? <span className="ap-buy-ok" role="status">{uploadNote}</span> : null}
      </div>

      <form className="cvr-form" onSubmit={(e) => void submitIntake(e)}>
        <div className="cvr-row-2">
          <label className="cvr-field">
            <span>Target role &amp; level</span>
            <input
              className="tm-input"
              placeholder="e.g. Senior Data Analyst · Bengaluru"
              value={targetRole}
              onChange={(e) => setTargetRole(e.target.value)}
              required
            />
          </label>
          <label className="cvr-field">
            <span>WhatsApp number</span>
            <input
              className="tm-input"
              inputMode="tel"
              autoComplete="tel"
              placeholder="98765 43210"
              value={whatsapp}
              onChange={(e) => setWhatsapp(e.target.value)}
              required
            />
          </label>
        </div>
        <label className="cvr-field">
          <span>What should we focus on? (optional)</span>
          <textarea
            className="tm-input cvr-area"
            rows={3}
            placeholder="Role switch goals, key projects/metrics to highlight, or a brief summary of your background if you have no CV yet."
            value={brief}
            onChange={(e) => setBrief(e.target.value)}
          />
        </label>
        <div className="cvr-actions">
          <Button type="submit" loading={busy === "submit"}>
            {busy === "submit" ? "Submitting…" : "Start CV rewrite"}
          </Button>
          {error ? <span className="ap-buy-error" role="status">{error}</span> : null}
        </div>
      </form>

      {showAltLinks ? (
        <div className="ap-held-uses">
          <span className="hc-card-meta">Or spend your check on:</span>
          <Link className="tm-link" href="/collections">One specific saved job</Link>
          <Link className="tm-link" href="/cv?view=cv#linkedin">LinkedIn profile rewrite</Link>
        </div>
      ) : null}
    </section>
  )
}
