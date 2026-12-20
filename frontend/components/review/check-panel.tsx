"use client"

/**
 * One Human Check on the reviewer desk: claim, read, write/upload, deliver.
 * - `cv_rewrite` / `cv_job`: view their uploaded CV text, edit directly inside
 *   Myro (saves to their Master/job CV) AND/OR upload a finished PDF/DOCX
 *   written outside Myro, then deliver with a note.
 * - `linkedin`: opens on Myro's draft (written on claim, from the CV).
 * - `search`: opens on the buyer's filing intake; the note is the plan.
 */

import { useEffect, useState } from "react"
import { useQuery, useQueryClient } from "@tanstack/react-query"
import { Download, FileEdit, Upload } from "lucide-react"

import { BlocksEditor, toBlocks, toEditable, type EditableBlocks } from "@/components/review/blocks-editor"
import { CVReviewerEditor, toCVStructured, toEditableCV, type EditableCV } from "@/components/review/cv-reviewer-editor"
import { Button } from "@/components/ui/button"
import { reviewer, type ReviewerCheck } from "@/lib/api"
import { formatDate, formatDateTime } from "@/lib/format"

const KIND_LABEL: Record<"cv_job" | "cv_rewrite" | "linkedin" | "search", string> = {
  cv_job: "CV check",
  cv_rewrite: "CV rewrite · 3-month support",
  linkedin: "LinkedIn rewrite",
  search: "Search call",
}

function waLink(number: string | null): string | null {
  const digits = (number ?? "").replace(/\D/g, "")
  return digits ? `https://wa.me/${digits}` : null
}

function downloadBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob)
  const a = document.createElement("a")
  a.href = url
  a.download = filename
  document.body.appendChild(a)
  a.click()
  a.remove()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

export function CheckPanel({
  adminToken,
  check,
  onChanged,
}: {
  adminToken: string
  check: ReviewerCheck
  onChanged: () => void
}) {
  const queryClient = useQueryClient()
  const [busy, setBusy] = useState<"claim" | "save_cv" | "upload" | "download" | "deliver" | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [statusMsg, setStatusMsg] = useState<string | null>(null)
  const [note, setNote] = useState("")
  const [blocks, setBlocks] = useState<EditableBlocks>(() => toEditable(check.draft))
  const [cvMode, setCvMode] = useState<"file" | "editor">("file")
  const [editableCV, setEditableCV] = useState<EditableCV>(() => toEditableCV(null))
  const [savedVersionId, setSavedVersionId] = useState<number | null>(null)
  const [uploadedName, setUploadedName] = useState<string | null>(check.delivered_file_name ?? null)

  const isCVCheck = check.kind === "cv_job" || check.kind === "cv_rewrite"

  useEffect(() => {
    setBlocks(toEditable(check.draft))
    setSavedVersionId(null)
    setUploadedName(check.delivered_file_name ?? null)
    setNote("")
    setError(null)
    setStatusMsg(null)
  }, [check.id, check.draft, check.delivered_file_name])

  const docQ = useQuery({
    queryKey: ["reviewer", "document", check.id],
    queryFn: () => reviewer.document(adminToken, check.id),
    enabled: isCVCheck && check.status === "in_review",
  })

  useEffect(() => {
    if (docQ.data) {
      setEditableCV(toEditableCV(docQ.data.cv_structured))
      if (docQ.data.delivered_file_name) {
        setUploadedName(docQ.data.delivered_file_name)
      }
    }
  }, [docQ.data])

  async function saveInMyro() {
    setBusy("save_cv")
    setError(null)
    setStatusMsg(null)
    try {
      const res = await reviewer.saveCV(adminToken, check.id, toCVStructured(editableCV))
      setSavedVersionId(res.version_id)
      setStatusMsg(`Saved to Myro (version #${res.version_id}). Ready to deliver.`)
      await queryClient.invalidateQueries({ queryKey: ["reviewer", "document", check.id] })
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not save CV to Myro.")
    } finally {
      setBusy(null)
    }
  }

  async function handleFileUpload(file: File | undefined) {
    if (!file) return
    setBusy("upload")
    setError(null)
    setStatusMsg(null)
    try {
      const res = await reviewer.uploadFile(adminToken, check.id, file)
      setUploadedName(res.delivered_file_name)
      setStatusMsg(`Uploaded ${res.delivered_file_name}. Ready to deliver.`)
      await queryClient.invalidateQueries({ queryKey: ["reviewer", "document", check.id] })
      onChanged()
    } catch (e) {
      setError(e instanceof Error ? e.message : "Upload failed. Check that it is a valid PDF or DOCX.")
    } finally {
      setBusy(null)
    }
  }

  async function handlePreviewFile() {
    setBusy("download")
    setError(null)
    try {
      const { blob, filename } = await reviewer.downloadFile(
        adminToken,
        check.id,
        uploadedName ?? "rewritten-cv.pdf",
      )
      downloadBlob(blob, filename)
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not download file.")
    } finally {
      setBusy(null)
    }
  }

  async function run(kind: "claim" | "deliver") {
    setBusy(kind)
    setError(null)
    setStatusMsg(null)
    try {
      if (kind === "claim") {
        await reviewer.claim(adminToken, check.id)
      } else if (check.kind === "linkedin") {
        await reviewer.deliver(adminToken, check.id, { note, blocks: toBlocks(blocks) })
      } else if (check.kind === "search") {
        await reviewer.deliver(adminToken, check.id, { note })
      } else {
        const versionId = savedVersionId ?? docQ.data?.version_id ?? undefined
        const hasFile = Boolean(uploadedName || docQ.data?.has_delivered_file || check.has_delivered_file)
        if (!versionId && !hasFile) {
          throw new Error("Save a rewritten CV in Myro or upload a finished PDF/DOCX before delivering.")
        }
        await reviewer.deliver(adminToken, check.id, {
          note,
          ...(versionId ? { reviewed_cv_version_id: versionId } : {}),
        })
      }
      onChanged()
    } catch (e) {
      setError(e instanceof Error ? e.message : "That did not go through. Try again.")
    } finally {
      setBusy(null)
    }
  }

  const wa = waLink(check.contact_whatsapp)
  const flags = check.draft?.flags ?? []

  return (
    <section className="rv-panel" aria-label="Human Check">
      <header className="rv-panel-head">
        <h2>{KIND_LABEL[check.kind ?? "cv_job"]}</h2>
        <span className="rv-meta">Due {formatDateTime(check.due_at ?? "")}</span>
      </header>
      <dl className="rv-facts">
        <dt>Buyer</dt>
        <dd>{check.buyer_email ?? check.user_id}</dd>
        {check.kind === "cv_job" ? (
          <>
            <dt>Job</dt>
            <dd>{check.job_id}</dd>
          </>
        ) : check.kind === "cv_rewrite" ? (
          <>
            <dt>Target role</dt>
            <dd>{check.target_role || "Not specified"}</dd>
            {check.brief ? (
              <>
                <dt>Notes</dt>
                <dd>{check.brief}</dd>
              </>
            ) : null}
            {check.support_until ? (
              <>
                <dt>3-mo window</dt>
                <dd>
                  Until {formatDate(check.support_until, "short")}
                  {check.revision_count > 0 ? ` · Pass ${check.revision_count + 1}` : " · Pass 1"}
                </dd>
              </>
            ) : null}
          </>
        ) : check.kind === "search" ? (
          <>
            <dt>Role</dt>
            <dd>{check.filing?.target_role || "Not given yet"}</dd>
            <dt>Cities</dt>
            <dd>{check.filing?.cities || "Not given yet"}</dd>
            <dt>Career pages</dt>
            <dd>{check.filing?.portals || "Not given yet"}</dd>
          </>
        ) : (
          <>
            <dt>Profile</dt>
            <dd>
              {check.linkedin_url ? (
                <a className="tm-link" href={check.linkedin_url} target="_blank" rel="noopener noreferrer">
                  {check.linkedin_url}
                </a>
              ) : null}
            </dd>
          </>
        )}
        <dt>WhatsApp</dt>
        <dd>
          {wa ? (
            <a className="tm-link" href={wa} target="_blank" rel="noopener noreferrer">{check.contact_whatsapp}</a>
          ) : (
            "Not given yet"
          )}
        </dd>
      </dl>

      {check.status === "queued" ? (
        <Button onClick={() => run("claim")} loading={busy === "claim"}>
          {busy === "claim" ? "Claiming…" : "Claim"}
        </Button>
      ) : (
        <>
          {check.kind === "linkedin" ? (
            <>
              {flags.length > 0 ? (
                <ul className="rv-flags">
                  {flags.map((f) => <li key={f}>{f}</li>)}
                </ul>
              ) : null}
              <BlocksEditor value={blocks} onChange={setBlocks} />
            </>
          ) : check.kind === "search" ? null : (
            <div className="rv-cv-work">
              <div className="rv-mode-row">
                <Button
                  type="button"
                  size="sm"
                  variant={cvMode === "file" ? "solid" : "outline"}
                  onClick={() => setCvMode("file")}
                >
                  <Upload size={14} aria-hidden="true" />
                  Upload finished PDF/DOCX
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant={cvMode === "editor" ? "solid" : "outline"}
                  onClick={() => setCvMode("editor")}
                >
                  <FileEdit size={14} aria-hidden="true" />
                  Edit CV inside Myro
                </Button>
              </div>

              {cvMode === "file" ? (
                <>
                  <div className="rv-upload-card">
                    <span className="rv-meta">
                      {uploadedName
                        ? `Attached file: ${uploadedName}`
                        : "Write the CV outside Myro (Word / Docs / Overleaf) and upload the final PDF or DOCX here:"}
                    </span>
                    <div className="rv-mode-row">
                      <label className="rv-file-label">
                        <Upload size={14} aria-hidden="true" />
                        <span>{busy === "upload" ? "Uploading…" : uploadedName ? "Replace PDF/DOCX" : "Choose PDF or DOCX"}</span>
                        <input
                          type="file"
                          accept=".pdf,.docx,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document"
                          disabled={busy === "upload"}
                          onChange={(e) => void handleFileUpload(e.target.files?.[0])}
                        />
                      </label>
                      {uploadedName ? (
                        <Button
                          type="button"
                          size="sm"
                          variant="outline"
                          onClick={() => void handlePreviewFile()}
                          loading={busy === "download"}
                        >
                          <Download size={14} aria-hidden="true" />
                          Verify file
                        </Button>
                      ) : null}
                    </div>
                  </div>
                  <div className="rv-field">
                    <span>
                      Buyer&apos;s current CV on Myro
                      {docQ.data?.source ? ` (${docQ.data.source})` : ""}
                    </span>
                    <pre className="rv-doc">
                      {docQ.data?.body_text ?? (docQ.isLoading ? "Loading…" : "No CV uploaded yet — use their notes above or WhatsApp them.")}
                    </pre>
                  </div>
                </>
              ) : (
                <div className="rv-cv-editor-wrap">
                  <CVReviewerEditor value={editableCV} onChange={setEditableCV} />
                  <div className="rv-mode-row">
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      onClick={() => void saveInMyro()}
                      loading={busy === "save_cv"}
                    >
                      {busy === "save_cv" ? "Saving to Myro…" : "Save CV to Myro"}
                    </Button>
                    {savedVersionId ? (
                      <span className="rv-meta">Saved version #{savedVersionId}</span>
                    ) : null}
                  </div>
                </div>
              )}
            </div>
          )}

          {statusMsg ? <p className="rv-ok" role="status">{statusMsg}</p> : null}

          <label className="rv-field">
            <span>Note to them</span>
            <textarea
              className="tm-input rv-area"
              rows={4}
              placeholder="Summarize what you changed and suggest slots for the 30-min WhatsApp call."
              value={note}
              onChange={(e) => setNote(e.target.value)}
            />
          </label>
          <Button onClick={() => run("deliver")} loading={busy === "deliver"}>
            {busy === "deliver" ? "Delivering…" : "Deliver"}
          </Button>
        </>
      )}
      {error ? <p className="rv-error" role="status">{error}</p> : null}
    </section>
  )
}
