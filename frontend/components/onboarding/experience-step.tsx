"use client"

import { useState } from "react"
import Link from "next/link"
import { ExternalLink, FileText } from "lucide-react"
import { CVUploadStep } from "@/components/cv/cv-upload-step"
import { Button } from "@/components/ui/button"
import { emitLoopStep } from "@/lib/api"
import { useLoopStepOnce } from "@/lib/hooks/use-loop-step-once"

interface Props {
  token: string | null
  busy: boolean
  error: string | null
  /** Backend code of the failure in `error`; "unreadable_text" opens the typed path. */
  errorCode?: string | null
  retryable?: boolean
  progressPct?: number | null
  onUpload: (file: File) => void
  onReject?: (rejection: { file: File; code: string; message: string }) => void
  onDescribe: (description: string) => void
  /** Guided questions, for someone who opened the box and had nothing to type. */
  onGuideMe: () => void
}

export function ExperienceStep({ token, busy, error, errorCode = null, retryable = false, progressPct = null, onUpload, onReject, onDescribe, onGuideMe }: Props) {
  // The upload was on screen. Without this, someone who never uploads is
  // indistinguishable from someone who never reached this step (R6).
  useLoopStepOnce(token, "upload_shown", "onboarding", "onboarding")
  const [describing, setDescribing] = useState(false)
  const [description, setDescription] = useState("")
  // A file with no readable text will fail the same way again. The error already says
  // to type instead, so put the box where they are reading rather than make them find it.
  const showDescribe = describing || errorCode === "unreadable_text"
  const words = description.trim().split(/\s+/).filter(Boolean).length
  // What they did before leaving. 23 of 53 partner arrivals left this screen
  // with `upload_shown` as their whole trail (2026-12-23): no step said whether
  // they had no file, wanted to type instead, or only wanted to see jobs.
  const note = (step: "upload_picker" | "upload_describe" | "upload_browse") =>
    emitLoopStep(token, step, "onboarding", "onboarding")

  return (
    // `showSteps={false}`: onboarding's rail is `JourneyProgress`, rendered by the
    // page above this. Two rails on consecutive screens made progress look like
    // it reset when the user moved from upload to review.
    <CVUploadStep busy={busy} error={error} retryable={retryable} progressPct={progressPct} inputSource="onboarding_upload" showSteps={false} onUpload={onUpload} onReject={onReject} onPickerOpen={() => note("upload_picker")}>
      {showDescribe && (
        <div className="mt-5">
          <label htmlFor="experience-description" className="text-sm font-medium text-[var(--tm-text)]">Describe your experience instead</label>
          <textarea id="experience-description" value={description} onChange={(event) => setDescription(event.target.value)} rows={6} placeholder="I work in product operations and have led..." className="tm-control-focus mt-2 w-full resize-y rounded-md border border-[var(--tm-border)] bg-[var(--tm-surface)] p-3 text-base leading-6 text-[var(--tm-text)] placeholder:text-[var(--tm-text-faint)]" />
          <p className="mt-2 text-right text-xs text-[var(--tm-text-faint)]">{words} / 30 words</p>
          {/* No longer a "preview". What you type becomes a real CV, scored the
              same way an uploaded one is — the estimate-range path is gone. */}
          <Button type="button" disabled={busy || words < 30} onClick={() => onDescribe(description.trim())} className="mt-3 min-h-12 w-full">
            <FileText className="size-4" aria-hidden="true" /> Build my CV from this
          </Button>
          {/* The guided questions live HERE, not as a third door on the first
              screen — "I don't know what to write" is a feeling you have with the
              box already open, not one you choose between before opening it. */}
          <button type="button" onClick={onGuideMe} disabled={busy} className="tm-control-focus mx-auto mt-3 block rounded px-3 py-2 text-sm text-[var(--tm-text-muted)] underline-offset-4 hover:underline">
            Not sure what to write? Answer a few questions instead
          </button>
        </div>
      )}

      {!busy && (
        <div className="mt-5 flex flex-wrap items-center justify-center gap-3">
          {!showDescribe && (
            <Button type="button" variant="outline" className="min-h-11" onClick={() => { note("upload_describe"); setDescribing(true) }}>
              No CV? Describe your experience
            </Button>
          )}
          <Button variant="outline" className="min-h-11" render={<Link href="/market" target="_blank" rel="opener" onClick={() => note("upload_browse")} />}>
            Browse jobs instead <ExternalLink className="size-4" aria-hidden="true" />
          </Button>
        </div>
      )}
    </CVUploadStep>
  )
}
