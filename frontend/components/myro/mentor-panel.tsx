"use client"

/**
 * Myro Mentor on screen: the button in the top bar, and the panel it opens.
 *
 * One panel for the whole app, mounted once per shell. On a desktop it floats at
 * the bottom right and the page stays usable beside it; on a phone it fills the
 * space between the two bars. The conversation is `store/mentorStore`.
 */
import * as React from "react"
import { createPortal } from "react-dom"
import Link from "next/link"
import { usePathname, useRouter } from "next/navigation"
import { useMutation, useQuery } from "@tanstack/react-query"
import { ExternalLink, X } from "lucide-react"

import { ApplyCapturePrompt } from "@/components/jobs/apply-capture-prompt"
import { useApplyCapture } from "@/components/jobs/use-apply-capture"
import { ChatSendButton } from "@/components/myro/chat-send-button"
import { SayPad } from "@/components/myro/say-pad"
import { MyroLogo } from "@/components/myro-logo"
import { MyroMark } from "@/components/myro-mark"
import { Button } from "@/components/ui/button"
import { dataKeys } from "@/lib/domain-data"
import { formatDate } from "@/lib/format"
import { applyLinkAttrs } from "@/lib/jobs/apply-transport"
import { mentor, mentorConfigured, type MentorCard, type MentorDue, type MentorMark, type MentorReview, type MentorVerdict } from "@/lib/mentor"
import { refresh, useMentorStore, type MentorEntry } from "@/store/mentorStore"
import { openRefreshGate } from "@/store/refreshGateStore"
import "./mentor-panel.css"

const PANEL_ID = "myro-mentor"
const DUE_STALE_MS = 10 * 60 * 1000
const STARTERS = [
  "What should I do next?",
  "Which job am I closest to?",
  "Catch up my CV",
  "Update my target roles & cities",
]
const MARKS: [MentorMark, string][] = [
  ["answers_it", "Answers it"],
  ["your_part", "Your part"],
  ["specific", "Specific"],
  ["result", "Result"],
]
const VERDICT: Record<MentorVerdict, string> = { ready: "Ready", close: "Close", weak: "Not yet" }

function cardKey(card: MentorCard, idx: number): string {
  const id = "job_id" in card && card.job_id ? card.job_id : "href" in card ? card.href : ""
  return `${card.kind}:${id}:${card.title}:${idx}`
}

/** Zero-LLM due-question check, deduplicated across desktop button, mobile tab and panel. */
export function useMentorDue(token: string | null): MentorDue | null {
  const { data } = useQuery({
    queryKey: dataKeys.mentorDue(),
    queryFn: () => mentor.due(token!),
    enabled: mentorConfigured && !!token,
    staleTime: DUE_STALE_MS,
    retry: false,
  })
  return data ?? null
}

/** The desktop top bar's door. The phone's is a tab in `mobile/shell`. */
export function MentorButton({ token, firstName }: { token: string | null; firstName: string | null }) {
  const open = useMentorStore((s) => s.open)
  const toggle = useMentorStore((s) => s.toggle)
  const due = useMentorDue(token)
  if (!mentorConfigured || !token) return null
  const isDue = Boolean(due?.due)
  return (
    <Button
      variant="neutral"
      size="sm"
      className="mentor-trigger"
      aria-expanded={open}
      aria-controls={PANEL_ID}
      aria-label={isDue ? "Myro Mentor, today's question is waiting" : undefined}
      onClick={() => toggle(token, firstName)}
    >
      <MyroMark size={15} aria-hidden />
      Myro Mentor
      {isDue ? <span className="mentor-due-dot" aria-hidden="true" /> : null}
    </Button>
  )
}

export function MentorPanel({ token }: { token: string | null }) {
  const open = useMentorStore((s) => s.open)
  if (!mentorConfigured || !token || !open) return null
  // Out of the shell: its enter animation and the page's own layers would clip a fixed child.
  return createPortal(<Panel token={token} />, document.body)
}

function Panel({ token }: { token: string }) {
  const { entries, doing, finding, answering, draft, setDraft, close, send, pickUp, nextQuestion } = useMentorStore()
  const thread = React.useRef<HTMLDivElement>(null)
  const box = React.useRef<HTMLTextAreaElement>(null)

  React.useEffect(() => {
    const box = thread.current
    // To the start of the newest thing said: a long review opens on its verdict, not its last line.
    const newest = box?.querySelector<HTMLElement>(".mentor-said:not(:has(~ .mentor-said))")
    if (box && newest) box.scrollTo({ top: newest.offsetTop - box.offsetTop - 14 })
  }, [entries.length, doing])

  // A keyboard that covers the panel on open would hide the question, so phones wait for a tap.
  React.useEffect(() => {
    if (answering || window.matchMedia("(min-width: 769px)").matches) box.current?.focus()
  }, [answering])

  React.useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") close() }
    document.addEventListener("keydown", onKey)
    return () => document.removeEventListener("keydown", onKey)
  }, [close])

  const fresh = !entries.some((e) => (e.kind === "said" && e.who === "me") || e.kind === "review")
  const asked = finding || entries.some((e) => e.kind === "question")

  return (
    <aside id={PANEL_ID} className="mentor" role="dialog" aria-label="Myro Mentor">
      <header className="mentor-head">
        <MyroLogo size={28} decorative />
        <div>
          <b>Myro Mentor</b>
          <span>Reads your CV and your jobs</span>
        </div>
        <Button variant="neutral" size="icon-sm" aria-label="Close Mentor" onClick={close}>
          <X aria-hidden strokeWidth={1.5} />
        </Button>
      </header>

      <div className="mentor-thread" ref={thread} aria-live="polite">
        {entries.map((entry) => <Entry key={entry.id} entry={entry} token={token} />)}
        {doing || finding ? (
          <p className="mentor-doing">
            <span aria-hidden><i /><i /><i /></span>
            {doing ?? "Finding today's question"}
          </p>
        ) : null}
      </div>

      {fresh && !answering ? (
        <div className="mentor-starters">
          {STARTERS.map((q) => (
            <Button key={q} variant="neutral" size="sm" disabled={doing !== null} onClick={() => void send(token, q)}>{q}</Button>
          ))}
          {!asked ? (
            <Button variant="neutral" size="sm" disabled={doing !== null} onClick={() => void nextQuestion(token, false)}>
              Practise a question
            </Button>
          ) : null}
        </div>
      ) : null}

      <form className="mentor-say" onSubmit={(e) => { e.preventDefault(); void send(token, draft) }}>
        {answering ? (
          <p className="mentor-answering">
            Your answer
            <Button type="button" variant="inline" onClick={() => pickUp(null)}>Cancel</Button>
          </p>
        ) : null}
        <SayPad
          ref={box}
          size="compact"
          value={draft}
          onChange={setDraft}
          onSubmit={() => void send(token, draft)}
          maxLength={4000}
          placeholder={answering ? "Answer as you would say it" : "Ask about a job, your CV, your prep"}
          aria-label={answering ? "Your answer" : "Ask Myro Mentor"}
        />
        <ChatSendButton hasText={!!draft.trim()} pending={doing !== null} onSend={() => void send(token, draft)} />
      </form>
    </aside>
  )
}

function Entry({ entry, token }: { entry: MentorEntry; token: string }) {
  const answering = useMentorStore((s) => s.answering)
  const pickUp = useMentorStore((s) => s.pickUp)

  if (entry.kind === "said") {
    const hasPrimary = Boolean(entry.cards?.some((c) => c.primary))
    return (
      <>
        <p className="mentor-said" data-who={entry.who} role={entry.failed ? "alert" : undefined}>{entry.text}</p>
        {entry.cards?.length || entry.retry ? (
          <div className="mentor-cards">
            {entry.cards?.map((card, idx) => (
              <Card key={cardKey(card, idx)} card={card} token={token} hasPrimary={hasPrimary} />
            ))}
            {entry.retry ? <Button variant="neutral" size="sm" onClick={entry.retry}>Try again</Button> : null}
          </div>
        ) : null}
      </>
    )
  }
  if (entry.kind === "question") {
    return (
      <>
        <div className="mentor-said" data-who="mentor">
          <b>Today&rsquo;s question</b>
          <p>{entry.question.text}</p>
          {entry.lastFix ? <p className="mentor-note">Last time: {entry.lastFix}</p> : null}
        </div>
        {answering?.id === entry.question.id ? null : (
          <div className="mentor-cards">
            <Button variant="outline" size="sm" onClick={() => pickUp(entry.question)}>Answer</Button>
          </div>
        )}
      </>
    )
  }
  const hasPrimary = entry.review.cards.some((c) => c.primary)
  return (
    <>
      <Review review={entry.review} />
      <div className="mentor-cards">
        {entry.review.verdict === "weak"
          ? <Button variant="outline" size="sm" onClick={() => pickUp(entry.question)}>Answer again</Button>
          : null}
        {entry.review.cards.map((card, idx) => (
          <Card key={cardKey(card, idx)} card={card} token={token} hasPrimary={hasPrimary} />
        ))}
        <Card card={{ kind: "practise", title: "Another question" }} token={token} hasPrimary={hasPrimary} />
      </div>
    </>
  )
}

function Review({ review }: { review: MentorReview }) {
  return (
    <div className="mentor-said mentor-review" data-who="mentor">
      <p className="mentor-verdict">
        <b data-verdict={review.verdict}>{VERDICT[review.verdict]}</b>
        <span className="mentor-note">Back {formatDate(review.next_due, "weekday")}</span>
      </p>
      <ul className="mentor-marks">
        {MARKS.map(([key, name]) => (
          <li key={key} aria-label={`${name}: ${review.marks[key]} of 2`}>
            <span aria-hidden>
              <i data-on={review.marks[key] > 0} />
              <i data-on={review.marks[key] > 1} />
            </span>
            {name}
          </li>
        ))}
      </ul>
      {review.good ? <p>{review.good}</p> : null}
      <p><b>Fix:</b> {review.fix}</p>
      {review.better ? <p className="mentor-better">{review.better}</p> : null}
    </div>
  )
}

type ApplyJobCardData = Extract<MentorCard, { kind: "apply_job" }>

/** Reuses the canonical `useApplyCapture` + `ApplyCapturePrompt` seam so Mentor apply clicks track intent and ask "Did you submit?". */
function ApplyJobCard({
  card,
  token,
  variant,
}: {
  card: ApplyJobCardData
  token: string
  variant: "solid" | "neutral"
}) {
  const close = useMentorStore((s) => s.close)
  const capture = useApplyCapture({
    token,
    job: {
      job_id: card.job_id,
      source_url: card.source_url,
      company: card.company,
      listing_venue: card.listing_venue,
      listing_confidence: card.listing_confidence,
    },
    surface: "other",
    intentSurface: "other",
    onSubmitted: () => refresh("apply_job"),
  })

  if (!capture.target.url) return null
  const hosted = capture.target.kind === "hosted"
  return (
    <>
      <Button
        variant={variant}
        size="sm"
        title={card.title}
        nativeButton={false}
        render={
          <a
            {...applyLinkAttrs(capture.target)}
            onClick={(e) => {
              const ok = capture.onApply(e)
              if (ok && hosted && window.matchMedia("(max-width: 768px)").matches) close()
            }}
          />
        }
      >
        <span className="mentor-card-title">{card.title}</span>
        {hosted ? null : <ExternalLink size={13} aria-hidden strokeWidth={1.75} />}
      </Button>
      {capture.state !== "idle" ? (
        <div className="mentor-apply-capture">
          <ApplyCapturePrompt
            capture={capture}
            copyJob={card.job_title ? { jobId: card.job_id, jobTitle: card.job_title, company: card.company } : undefined}
          />
        </div>
      ) : null}
    </>
  )
}

function Card({ card, token, hasPrimary }: { card: MentorCard; token: string; hasPrimary: boolean }) {
  const nextQuestion = useMentorStore((s) => s.nextQuestion)
  const close = useMentorStore((s) => s.close)
  const router = useRouter()
  const pathname = usePathname()
  const tap = useMutation({ mutationFn: () => mentor.tap(token, card), onSuccess: () => refresh(card.kind) })
  const variant: "solid" | "neutral" = card.primary || (card.kind === "run_search" && !hasPrimary) ? "solid" : "neutral"

  if (card.kind === "apply_job") {
    return <ApplyJobCard card={card} token={token} variant={variant} />
  }
  if (card.kind === "practise") {
    return (
      <Button variant={variant} size="sm" onClick={() => void nextQuestion(token, true, card.job_id ?? null)}>
        {card.title}
      </Button>
    )
  }
  if (card.kind === "run_search") {
    return (
      <Button
        variant={variant}
        size="sm"
        onClick={() => {
          close()
          openRefreshGate("review")
          // The search lives on Jobs. From any other page this button did nothing.
          if (!pathname.startsWith("/market")) router.push("/market")
        }}
      >
        {card.title}
      </Button>
    )
  }
  if (card.kind === "open") {
    const external = /^https?:\/\//i.test(card.href)
    if (external) {
      return (
        <Button
          variant={variant}
          size="sm"
          nativeButton={false}
          render={<a href={card.href} target="_blank" rel="noopener noreferrer" />}
        >
          <span className="mentor-card-title">{card.title}</span>
          <ExternalLink size={13} aria-hidden strokeWidth={1.75} />
        </Button>
      )
    }
    // On a phone the panel covers the page it opens, so it steps aside.
    const leave = () => { if (window.matchMedia("(max-width: 768px)").matches) close() }
    return (
      <Button variant={variant} size="sm" nativeButton={false} onClick={leave} render={<Link href={card.href} />}>
        <span className="mentor-card-title">{card.title}</span>
      </Button>
    )
  }
  return (
    <>
      <Button variant={variant} size="sm" title={card.title} loading={tap.isPending} disabled={tap.isSuccess} onClick={() => tap.mutate()}>
        <span className="mentor-card-title">{tap.data ?? card.title}</span>
      </Button>
      {tap.isError ? <p role="alert" className="mentor-error">{tap.error.message}</p> : null}
    </>
  )
}
