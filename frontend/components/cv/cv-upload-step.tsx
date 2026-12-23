"use client"

import { useEffect, useRef, useState, type MutableRefObject, type ReactNode } from "react"
import { LoaderCircle, Upload } from "lucide-react"
import { Button } from "@/components/ui/button"
import { CV_UPLOAD_ACCEPT, CV_UPLOAD_FORMATS, preflightCVUploadFile } from "@/lib/cv-file-detect"
import { cn } from "@/lib/utils"

const STALL_MS = 8000

const STEPS = [
  { n: "01", label: "Upload your CV" },
  { n: "02", label: "Get your Myro Score" },
  { n: "03", label: "Tailor and apply" },
] as const

interface CVUploadStepProps {
  busy: boolean
  error?: string | null
  /** The failure in `error` could succeed if the same file is sent again. Shows Try again. */
  retryable?: boolean
  inputSource?: string
  /** Bytes-sent percentage of the in-flight transfer, when the caller has one. */
  progressPct?: number | null
  /**
   * Show the product-arc rail (Upload → Score → Tailor). True for the standalone
   * CV Hub, where this IS the whole context. False inside onboarding, which has
   * its own rail — rendering both put two different three-step models on two
   * consecutive screens and made progress look like it reset.
   */
  showSteps?: boolean
  onUpload: (file: File) => void
  /**
   * A file this surface refused before any upload started. The owner records it —
   * this component is presentational and holds no token. Anonymous surfaces omit it.
   */
  onReject?: (rejection: { file: File; code: string; message: string }) => void
  /** The file chooser opened. A pick that follows is recorded by the upload itself;
   *  this is what tells "opened it and had nothing to choose" from "never tried". */
  onPickerOpen?: () => void
  /**
   * One row under a heading the owner renders, instead of the page-sized drop
   * box with its own title. Onboarding opens on jobs; the upload is the line
   * above them for whoever arrived with a CV.
   */
  compact?: boolean
  /** Filled with a function that opens the file chooser, for a control the
   *  owner renders elsewhere ("Upload CV for this job"). Call it inside the
   *  click handler: a chooser opened outside a user gesture is blocked. */
  openPickerRef?: MutableRefObject<(() => void) | null>
  children?: ReactNode
}

/**
 * The canonical first-CV upload surface. Both the authenticated onboarding
 * flow and the direct CV Hub use this visual contract; their alternate paths
 * (description vs. anonymous paste) are supplied as children.
 */
export function CVUploadStep({ busy, error = null, retryable = false, inputSource, progressPct = null, showSteps = true, onUpload, onReject, onPickerOpen, compact = false, openPickerRef, children }: CVUploadStepProps) {
  const inputRef = useRef<HTMLInputElement>(null)
  const [fileError, setFileError] = useState<string | null>(null)
  const [dragOver, setDragOver] = useState(false)
  const [stalled, setStalled] = useState(false)
  // The last file that passed preflight, so Try again re-sends it instead of
  // making someone on a weak connection find and pick it a second time.
  const [lastFile, setLastFile] = useState<File | null>(null)

  // A transfer that has not moved for this long is not "sending" any more — say so
  // while it is still going, instead of leaving 0% until it finally fails.
  useEffect(() => {
    setStalled(false)
    if (!busy) return
    const timer = window.setTimeout(() => setStalled(true), STALL_MS)
    return () => window.clearTimeout(timer)
  }, [busy, progressPct])

  async function accept(file: File) {
    const check = await preflightCVUploadFile(file)
    if (!check.ok) {
      setFileError(check.message)
      onReject?.({ file, code: check.code, message: check.message })
      return
    }
    const safeFile = file.name === check.safeName && file.type === check.mime
      ? file
      : new File([file], check.safeName, { type: check.mime })
    setFileError(null)
    setLastFile(safeFile)
    onUpload(safeFile)
  }

  function openPicker() {
    onPickerOpen?.()
    inputRef.current?.click()
  }
  useEffect(() => {
    if (!openPickerRef) return
    openPickerRef.current = openPicker
    return () => { openPickerRef.current = null }
  })

  const message = fileError ?? error
  // Only a real percentage earns a bar — including 100%, which is still the
  // send until this surface unmounts. The multipart fallback reports none, and
  // a fake bar over an unmeasured wait is worse than no bar. Analysis is a
  // different screen; this one never claims it.
  const measured = busy && progressPct !== null

  return (
    <section className={cn("w-full", !compact && "max-w-xl")} aria-labelledby={compact ? undefined : "cv-upload-title"} aria-label={compact ? "Upload your CV" : undefined}>
      {!compact && <h1 id="cv-upload-title" className="text-balance text-3xl font-semibold tracking-normal text-[var(--tm-text)]">
        Upload your CV
      </h1>}
      {showSteps && !compact && <ol className="mt-4 grid grid-cols-3 gap-2" aria-label="What happens next">
        {STEPS.map((step, index) => {
          const current = index === 0
          return (
            <li
              key={step.n}
              aria-current={current ? "step" : undefined}
              className={cn("rounded-md border px-3 py-2", current ? "border-[var(--tm-border)] bg-[var(--tm-surface)]" : "border-transparent")}
            >
              <span className="block font-mono text-xs uppercase tracking-wide text-[var(--tm-text-muted)]">Step {step.n}</span>
              <span className={cn("mt-0.5 block text-sm leading-5", current ? "font-medium text-[var(--tm-text)]" : "text-[var(--tm-text-muted)]")}>
                {step.label}
              </span>
            </li>
          )
        })}
      </ol>}

      <div
        className={compact ? "mt-4" : "mt-6"}
        onDragOver={(event) => { event.preventDefault(); setDragOver(true) }}
        onDragLeave={() => setDragOver(false)}
        onDrop={(event) => {
          event.preventDefault()
          setDragOver(false)
          const file = event.dataTransfer.files?.[0]
          if (file) void accept(file)
        }}
      >
        <button
          type="button"
          onClick={openPicker}
          disabled={busy}
          aria-busy={busy}
          className={cn(
            "tm-control-focus flex w-full cursor-pointer rounded-md border border-dashed",
            compact ? "min-h-14 flex-row items-center gap-3 px-3 text-left" : "min-h-52 flex-col items-center justify-center gap-3 px-6 text-center",
            dragOver ? "border-[var(--tm-interactive)] bg-[var(--tm-int-bg-wash)]" : "border-[var(--tm-border)] bg-[var(--tm-surface)] hover:border-[var(--tm-interactive)]",
          )}
        >
          {compact ? (
            <>
              <span className="flex size-9 shrink-0 items-center justify-center rounded-full bg-[var(--tm-int-bg-wash)] text-[var(--tm-interactive)]">
                {busy ? <LoaderCircle className="size-5 animate-spin" aria-hidden="true" /> : <Upload className="size-5" strokeWidth={1.5} aria-hidden="true" />}
              </span>
              <span className="min-w-0 flex-1">
                <span className="block truncate text-sm font-medium text-[var(--tm-text)]">{busy ? "Sending your CV…" : <>Have your CV?<span className="hidden sm:inline"> Drop it here</span></>}</span>
                {measured ? (
                  <span className="mt-1.5 block h-1 w-full max-w-64 overflow-hidden rounded-full bg-[var(--tm-border)]" aria-hidden="true">
                    <span className="block h-full rounded-full bg-[var(--tm-interactive)] transition-[width] duration-200 ease-out" style={{ width: `${progressPct}%` }} />
                  </span>
                ) : null}
              </span>
              {!busy && <span className="shrink-0 rounded-md border border-[var(--tm-border)] px-3 py-2 text-sm text-[var(--tm-text)]">Choose file</span>}
            </>
          ) : (<>
          <span className="flex size-12 items-center justify-center rounded-full bg-[var(--tm-int-bg-wash)] text-[var(--tm-interactive)]">
            {busy ? <LoaderCircle className="size-6 animate-spin" aria-hidden="true" /> : <Upload className="size-6" aria-hidden="true" />}
          </span>
          <span className="text-lg font-medium text-[var(--tm-text)]">
            {busy ? "Sending your CV…" : "Drop your CV here, or choose a file"}
          </span>
          {measured ? (
            <span className="flex w-full max-w-64 flex-col gap-1.5" aria-hidden="true">
              <span className="h-1 w-full overflow-hidden rounded-full bg-[var(--tm-border)]">
                <span className="block h-full rounded-full bg-[var(--tm-interactive)] transition-[width] duration-200 ease-out" style={{ width: `${progressPct}%` }} />
              </span>
              <span className="font-mono text-xs tabular-nums text-[var(--tm-text-muted)]">{progressPct}%</span>
            </span>
          ) : !busy ? (
            <span className="text-sm text-[var(--tm-text-muted)]">{CV_UPLOAD_FORMATS}, up to 10 MB</span>
          ) : null}
          </>)}
        </button>
        <input
          ref={inputRef}
          type="file"
          accept={CV_UPLOAD_ACCEPT}
          className="sr-only"
          data-source={inputSource}
          onChange={(event) => {
            const file = event.target.files?.[0]
            if (file) void accept(file)
            event.target.value = ""
          }}
        />
      </div>

      {busy && stalled && (
        <p role="status" className="mt-3 text-sm text-[var(--tm-text-muted)]">Still sending. Your connection looks slow. Keep this page open.</p>
      )}
      {message && <p role="alert" className="mt-3 text-sm text-[var(--tm-danger)]">{message}</p>}
      {!busy && !fileError && error && retryable && lastFile && (
        <Button type="button" variant="outline" className="mt-3 min-h-12 w-full" onClick={() => onUpload(lastFile)}>
          Try again
        </Button>
      )}
      {children}
    </section>
  )
}
