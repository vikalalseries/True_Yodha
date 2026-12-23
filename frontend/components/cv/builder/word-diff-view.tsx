/**
 * Grammarly-style word-level diff & JD evidence views for Tailor with Mentor.
 *
 * Uses Myro's semantic tokens (--tm-danger-* for removed words, --tm-success-*
 * for added words, --tm-int-* for JD skill highlights) so changes read in half
 * a second on both light and dark surfaces.
 */
"use client"

import { useEffect, useMemo, useRef } from "react"
import { Button } from "@/components/ui/button"
import {
  diffSkillLines,
  diffWords,
  highlightTerms,
  splitJdParagraphs,
} from "@/lib/cv/word-diff"
import { Icon } from "./icons"

export function InlineWordDiff({
  before,
  after,
  streaming = false,
}: {
  before: string
  after: string
  streaming?: boolean
}) {
  const tokens = useMemo(() => diffWords(before, after), [before, after])
  if (!after.trim()) return null

  return (
    <span className="cvb-diff-inline">
      {tokens.map((tok, i) => {
        if (tok.kind === "del") {
          return (
            <del key={i} className="cvb-diff-del">
              {tok.text}
            </del>
          )
        }
        if (tok.kind === "ins") {
          return (
            <ins key={i} className="cvb-diff-ins">
              {tok.text}
            </ins>
          )
        }
        return <span key={i}>{tok.text}</span>
      })}
      {streaming && (
        <span className="cvb-rw-caret" aria-hidden>
          ▍
        </span>
      )}
    </span>
  )
}

/** Two readable lists: the line on the CV now, then the proposed one. */
export function SkillsLineDiff({ before, after }: { before: string; after: string }) {
  const lines = useMemo(() => diffSkillLines(before, after), [before, after])
  const rows = [
    { label: "Yours", items: lines.before, Mark: "del" as const },
    { label: "New", items: lines.after, Mark: "ins" as const },
  ]

  return (
    <>
      {rows.map(({ label, items, Mark }) => (
        <span key={label} className="cvb-skills-line">
          <span className="cvb-skills-line-label">{label}</span>
          {items.map((item, i) => (
            <span key={i}>
              {i > 0 && ", "}
              {item.changed ? <Mark className={`cvb-diff-${Mark}`}>{item.text}</Mark> : item.text}
            </span>
          ))}
        </span>
      ))}
    </>
  )
}

export function HighlightedText({
  text,
  terms,
}: {
  text: string
  terms: string[]
}) {
  const segments = useMemo(() => highlightTerms(text, terms), [text, terms])
  return (
    <>
      {segments.map((seg, i) =>
        seg.match ? (
          <mark key={i} className="cvb-jd-mark">
            {seg.text}
          </mark>
        ) : (
          <span key={i}>{seg.text}</span>
        ),
      )}
    </>
  )
}

export function JdProofBlock({
  excerpts,
  terms,
  hasFullJd = false,
  onOpenFullJd,
}: {
  excerpts: string[]
  terms: string[]
  hasFullJd?: boolean
  onOpenFullJd?: () => void
}) {
  if (excerpts.length === 0) return null

  return (
    <div className="cvb-gs-jd-proof">
      <div className="cvb-gs-jd-proof-head">
        <span className="cvb-gs-jd-proof-label">From the job description</span>
        {hasFullJd && onOpenFullJd && (
          <Button variant="outline" size="sm" className="cvb-gs-jd-btn" onClick={onOpenFullJd}>
            <Icon name="file" size={13} /> Read full JD
          </Button>
        )}
      </div>
      <ul className="cvb-gs-jd-quotes">
        {excerpts.map((quote, i) => (
          <li key={i} className="cvb-gs-jd-quote">
            “<HighlightedText text={quote} terms={terms} />”
          </li>
        ))}
      </ul>
    </div>
  )
}

export function FullJdPanel({
  jobTitle,
  company,
  jdText,
  terms,
  onBack,
  backLabel = "Back",
}: {
  jobTitle: string
  company: string | null
  jdText: string
  terms: string[]
  onBack: () => void
  backLabel?: string
}) {
  const paragraphs = useMemo(() => splitJdParagraphs(jdText), [jdText])
  const firstMatchRef = useRef<HTMLParagraphElement | null>(null)

  const matchIndices = useMemo(() => {
    const matched = new Set<number>()
    paragraphs.forEach((p, idx) => {
      if (highlightTerms(p, terms).some(s => s.match)) matched.add(idx)
    })
    return matched
  }, [paragraphs, terms])

  const firstMatchIdx = useMemo(() => {
    for (let i = 0; i < paragraphs.length; i += 1) {
      if (matchIndices.has(i)) return i
    }
    return -1
  }, [paragraphs.length, matchIndices])

  useEffect(() => {
    firstMatchRef.current?.scrollIntoView({ behavior: "smooth", block: "center" })
  }, [firstMatchIdx])

  return (
    <div className="cvb-gs-jd-panel">
      <div className="cvb-gs-jd-panel-head">
        <Button variant="neutral" size="sm" onClick={onBack}>
          <Icon name="chevron-left" size={13} /> {backLabel}
        </Button>
        <div className="cvb-gs-jd-panel-meta">
          <span className="cvb-gs-jd-panel-role">
            {company ? `${company} · ` : ""}{jobTitle}
          </span>
          {matchIndices.size > 0 && (
            <span className="cvb-gs-jd-match-pill">
              {matchIndices.size} matching {matchIndices.size === 1 ? "line" : "lines"} highlighted
            </span>
          )}
        </div>
      </div>

      <div className="cvb-gs-jd-panel-scroll">
        {paragraphs.map((para, i) => {
          const isHit = matchIndices.has(i)
          return (
            <p
              key={i}
              ref={i === firstMatchIdx ? firstMatchRef : undefined}
              className={`cvb-gs-jd-para${isHit ? " is-match" : ""}`}
            >
              <HighlightedText text={para} terms={terms} />
            </p>
          )
        })}
      </div>

      <div className="cvb-gs-jd-panel-foot">
        <Button variant="solid" size="sm" onClick={onBack}>
          {backLabel}
        </Button>
      </div>
    </div>
  )
}
