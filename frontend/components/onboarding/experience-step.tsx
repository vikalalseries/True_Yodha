"use client"

import { useRef, useState } from "react"
import { FileText, X } from "lucide-react"
import { CVUploadStep } from "@/components/cv/cv-upload-step"
import { RoleDoor } from "@/components/onboarding/role-door"
import { Button } from "@/components/ui/button"
import { emitLoopStep, type RoleDoorJob } from "@/lib/api"
import { useLoopStepOnce } from "@/lib/hooks/use-loop-step-once"

interface Props {
  token: string | null
  busy: boolean
  error: string | null
  /** Backend code of the failure in `error`; "unreadable_text" opens the typed path. */
  errorCode?: string | null
  retryable?: boolean
  progressPct?: number | null
  /** `jobId`: the job whose "Upload CV for this job" started it, carried to its tailored CV. */
  onUpload: (file: File, jobId: string | null) => void
  onReject?: (rejection: { file: File; code: string; message: string }) => void
  onDescribe: (description: string, jobId: string | null) => void
  /** Guided questions, for someone who opened the box and had nothing to type. */
  onGuideMe: () => void
}

/**
 * The first screen after sign-in. It opens on live jobs, not on an upload box:
 * 23 of 53 partner arrivals left the upload-only screen with nothing done
 * (2026-12-23), most likely with no CV to hand, after a partner page that had
 * promised them jobs. The upload stays one row at the top for whoever has a CV.
 */
export function ExperienceStep({ token, busy, error, errorCode = null, retryable = false, progressPct = null, onUpload, onReject, onDescribe, onGuideMe }: Props) {
  // The upload was on screen. Without this, someone who never uploads is
  // indistinguishable from someone who never reached this step (R6).
  useLoopStepOnce(token, "upload_shown", "onboarding", "onboarding")
  const [describing, setDescribing] = useState(false)
  const [description, setDescription] = useState("")
  const [armed, setArmed] = useState<RoleDoorJob | null>(null)
  const openPicker = useRef<(() => void) | null>(null)
  // A file with no readable text will fail the same way again. The error already says
  // to type instead, so put the box where they are reading rather than make them find it.
  const showDescribe = describing || errorCode === "unreadable_text"
  const words = description.trim().split(/\s+/).filter(Boolean).length
  const note = (step: "upload_picker" | "upload_describe") =>
    emitLoopStep(token, step, "onboarding", "onboarding")
  const jobId = armed?.job_id ?? null

  return (
    <div className="w-full max-w-5xl">
      <h1 className="truncate text-2xl font-semibold tracking-normal text-[var(--tm-text)] sm:text-3xl">Jobs you can apply to today</h1>
      {armed && !busy && (
        <p className="mt-3 flex min-w-0 items-center gap-2 text-sm text-[var(--tm-text-muted)]">
          <span className="truncate">For {armed.title}{armed.company ? ` at ${armed.company}` : ""}</span>
          <button type="button" aria-label="Not for this job" onClick={() => setArmed(null)} className="tm-control-focus shrink-0 cursor-pointer rounded p-1 hover:text-[var(--tm-text)]">
            <X className="size-4" strokeWidth={1.5} aria-hidden="true" />
          </button>
        </p>
      )}
      <CVUploadStep
        compact
        openPickerRef={openPicker}
        busy={busy}
        error={error}
        retryable={retryable}
        progressPct={progressPct}
        inputSource="onboarding_upload"
        showSteps={false}
        onUpload={(file) => onUpload(file, jobId)}
        onReject={onReject}
        onPickerOpen={() => note("upload_picker")}
      >
        {showDescribe && (
          <div className="mt-5">
            <label htmlFor="experience-description" className="text-sm font-medium text-[var(--tm-text)]">Describe your experience instead</label>
            <textarea id="experience-description" value={description} onChange={(event) => setDescription(event.target.value)} rows={6} placeholder="I work in product operations and have led..." className="tm-control-focus mt-2 w-full resize-y rounded-md border border-[var(--tm-border)] bg-[var(--tm-surface)] p-3 text-base leading-6 text-[var(--tm-text)] placeholder:text-[var(--tm-text-faint)]" />
            <p className="mt-2 text-right text-xs text-[var(--tm-text-faint)]">{words} / 30 words</p>
            {/* What you type becomes a real CV, scored the same way an uploaded one is. */}
            <Button type="button" disabled={busy || words < 30} onClick={() => onDescribe(description.trim(), jobId)} className="mt-3 min-h-12 w-full">
              <FileText className="size-4" aria-hidden="true" /> Build my CV from this
            </Button>
            {/* The guided questions live HERE, not as another door on the first
                screen: "I don't know what to write" is a feeling you have with the
                box already open, not one you choose between before opening it. */}
            <button type="button" onClick={onGuideMe} disabled={busy} className="tm-control-focus mx-auto mt-3 block rounded px-3 py-2 text-sm text-[var(--tm-text-muted)] underline-offset-4 hover:underline">
              Not sure what to write? Answer a few questions instead
            </button>
          </div>
        )}
      </CVUploadStep>

      {!busy && token && (
        <RoleDoor
          token={token}
          armedJobId={jobId}
          onUploadFor={(job) => {
            setArmed(job)
            openPicker.current?.()
          }}
        />
      )}

      {!busy && !showDescribe && (
        <p className="mt-6 border-t border-[var(--tm-border-soft)] pt-4 text-sm text-[var(--tm-text-muted)]">
          No CV?{" "}
          <button
            type="button"
            className="tm-link tm-control-focus inline-flex min-h-11 cursor-pointer items-center rounded px-1 align-middle underline-offset-4 hover:underline"
            onClick={() => {
              note("upload_describe")
              setDescribing(true)
              // The box opens at the top, under the upload; on a phone that is
              // a screen of jobs away from this link. Focus takes them there.
              window.requestAnimationFrame(() => document.getElementById("experience-description")?.focus())
            }}
          >
            Describe your experience
          </button>
        </p>
      )}
    </div>
  )
}
