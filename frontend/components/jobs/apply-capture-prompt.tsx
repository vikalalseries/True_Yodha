"use client"

import * as React from "react"
import { Button } from "@/components/ui/button"
import type { ApplyCapture } from "./use-apply-capture"
import { POSTING_CLOSED_NOTICE } from "@/lib/jobs/detail-model"
import { SimilarOpenRoles } from "./similar-open-roles"

/**
 * Apply Transport (presentation half, web) — renders the capture band off the
 * headless `ApplyCapture.state`. Styled with `--tm-*`; the mobile design system
 * has its own `.mm-*` adapter. Render it near a drawer/card footer.
 *
 * The user, not an outbound click, owns the application truth.
 */
export function ApplyCapturePrompt({
  capture,
  copyJob,
}: {
  capture: ApplyCapture
  /** Optional role/ID context so seekers landing on a careers search page can
   *  copy-paste the job title or Job ID in one click. */
  copyJob?: { jobId: string; jobTitle: string; company?: string | null }
}) {
  const [copied, setCopied] = React.useState<"id" | "title" | null>(null)
  function copyText(kind: "id" | "title", value: string) {
    if (!value || typeof navigator === "undefined" || !navigator.clipboard) return
    void navigator.clipboard.writeText(value).then(() => {
      setCopied(kind)
      setTimeout(() => setCopied(prev => (prev === kind ? null : prev)), 1800)
    }).catch(() => {})
  }
  const showCopyControls = Boolean(copyJob && (copyJob.jobId || copyJob.jobTitle))
  const copyControls = showCopyControls && copyJob ? (
    <span style={{ display: "inline-flex", alignItems: "center", gap: 6, marginLeft: "auto", flexWrap: "wrap" }}>
      {copyJob.jobTitle && (
        <Button
          variant="outline"
          size="sm"
          onClick={() => copyText("title", copyJob.jobTitle)}
          title={`Copy "${copyJob.jobTitle}"`}
        >
          {copied === "title" ? "✓ Copied title" : "Copy role title"}
        </Button>
      )}
      {copyJob.jobId && !copyJob.jobId.startsWith("ext_") && (
        <Button
          variant="neutral"
          size="sm"
          onClick={() => copyText("id", copyJob.jobId)}
          title={`Copy Job ID ${copyJob.jobId}`}
        >
          {copied === "id" ? "✓ Copied ID" : `Copy ID · ${copyJob.jobId}`}
        </Button>
      )}
    </span>
  ) : null
  if (capture.state === "checking") {
    return (
      <div style={bandStyle} role="status">
        <span style={{ color: "var(--tm-text-muted)" }}>
          Checking whether this listing is still open…
        </span>
      </div>
    )
  }
  if (capture.state === "closed") {
    // Gone, and what is still open like it: the same on every surface, whether
    // Myro found the close or the person came back and reported the link gone.
    return (
      <div style={{ ...bandStyle, flexDirection: "column", alignItems: "flex-start" }} role="status">
        <span style={{ color: "var(--tm-danger)", fontWeight: 600 }}>
          {POSTING_CLOSED_NOTICE}
        </span>
        <SimilarOpenRoles token={capture.token} jobId={capture.jobId} />
      </div>
    )
  }
  if (capture.state === "asking") {
    return (
      <div
        style={{
          display: "flex", alignItems: "center", gap: 8, padding: "10px 24px",
          borderTop: "1px solid var(--tm-border-soft)", background: "var(--tm-int-bg-wash)",
          fontSize: "var(--tm-fs-caption)", flexWrap: "wrap",
        }}
      >
        <span style={{ color: "var(--tm-text)", fontWeight: 600 }}>Did you submit?</span>
        <Button variant="solid" size="sm" loading={capture.pending} onClick={() => capture.answer("submitted")}>
          Yes
        </Button>
        <Button variant="neutral" size="sm" disabled={capture.pending} onClick={() => capture.answer("not_yet")}>
          Not yet
        </Button>
        <Button variant="danger" size="sm" disabled={capture.pending} onClick={() => capture.answer("couldnt")}>
          Couldn&rsquo;t apply
        </Button>
        {copyControls}
      </div>
    )
  }
  if (capture.state === "issue") {
    return (
      <div style={bandStyle}>
        <span style={{ color: "var(--tm-text)", fontWeight: 600 }}>What blocked you?</span>
        <Button variant="danger" size="sm" disabled={capture.pending} onClick={() => capture.reportIssue("link_gone")}>Link gone</Button>
        <Button variant="danger" size="sm" disabled={capture.pending} onClick={() => capture.reportIssue("wrong_page")}>Wrong page</Button>
        <Button variant="danger" size="sm" disabled={capture.pending} onClick={() => capture.reportIssue("wrong_role")}>Wrong role</Button>
        <Button variant="danger" size="sm" disabled={capture.pending} onClick={() => capture.reportIssue("technical")}>Technical issue</Button>
      </div>
    )
  }
  const message = capture.state === "saved"
    ? "Kept in Saved"
    : capture.state === "submitted"
      ? "Marked applied"
      : capture.state === "reported"
        ? "Thanks — flagged"
        : null
  // Terminal states say what happened and stop. "What next" is the topbar Next
  // chip's one job — it knows the whole pipeline, where this band only knows one
  // job, and it was the affordance already wired on every surface. The inline
  // "Find similar roles" here answered nothing on the CV surfaces, which never
  // passed an onFindSimilar at all.
  if (message) {
    return (
      <div style={bandStyle}>
        <span style={{ color: "var(--tm-text-muted)" }}>{message}</span>
      </div>
    )
  }
  if (capture.state === "error") {
    return (
      <div style={{ ...bandStyle, justifyContent: "space-between" }} role="alert">
        <span style={{ color: "var(--tm-danger)" }}>Couldn&rsquo;t save that update</span>
        <Button variant="outline" size="sm" loading={capture.pending} onClick={capture.retry}>
          {capture.pending ? "Saving…" : "Retry"}
        </Button>
      </div>
    )
  }
  return null
}

const bandStyle: React.CSSProperties = {
  display: "flex", alignItems: "center", gap: 8, padding: "10px 24px",
  borderTop: "1px solid var(--tm-border-soft)", background: "var(--tm-int-bg-wash)",
  fontSize: "var(--tm-fs-caption)", flexWrap: "wrap",
}
