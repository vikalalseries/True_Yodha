"use client"

/**
 * CoachCard: today's interview question, from what this room's job asks for.
 *
 * The question, the marks and when it comes back are the career agent's
 * (`lib/coach.ts`). This card draws them and does two things of its own: it
 * draws nothing for a person the coach is not open to, and it tells the room to
 * re-read its steps when an answer moved one.
 */
import * as React from "react"
import Link from "next/link"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"

import { Button } from "@/components/ui/button"
import { Skeleton } from "@/components/ui/skeleton"
import {
  coach,
  coachConfigured,
  type CoachMark,
  type CoachReview,
  type CoachStoryCard,
  type CoachVerdict,
} from "@/lib/coach"
import { dataKeys } from "@/lib/domain-data"
import { formatDate } from "@/lib/format"
import "./coach-card.css"

const MARKS: [CoachMark, string][] = [
  ["answers_it", "Answers it"],
  ["your_part", "Your part"],
  ["specific", "Specific"],
  ["result", "Result"],
]
const VERDICT: Record<CoachVerdict, string> = { ready: "Ready", close: "Close", weak: "Not yet" }

export function CoachCard({ token, jobId }: { token: string; jobId: string | null }) {
  const open = useQuery({
    queryKey: ["coach", "open"],
    queryFn: () => coach.isOpen(token),
    enabled: coachConfigured && !!token,
    staleTime: Infinity,
    retry: false,
  })
  if (!open.data) return null
  // A room change is a new question: nothing typed for one job may follow to the next.
  return <Today key={jobId ?? "role"} token={token} jobId={jobId} />
}

function Today({ token, jobId }: { token: string; jobId: string | null }) {
  const queryClient = useQueryClient()
  const [turn, setTurn] = React.useState(0)
  const [answer, setAnswer] = React.useState("")
  const [review, setReview] = React.useState<CoachReview | null>(null)

  const today = useQuery({
    queryKey: ["coach", "today", jobId, turn],
    queryFn: () => coach.today(token, jobId, turn > 0),
    staleTime: 5 * 60 * 1000,
    retry: false,
  })
  const submit = useMutation({
    mutationFn: (question: string) => coach.practise(token, question, answer),
    onSuccess: (got) => {
      setReview(got)
      if (got.moved_room) void queryClient.invalidateQueries({ queryKey: dataKeys.prepLadder() })
      if (got.moved_room && jobId) void queryClient.invalidateQueries({ queryKey: dataKeys.prepRehearsal(jobId) })
    },
  })

  function another() {
    setAnswer("")
    setReview(null)
    submit.reset()
    setTurn((n) => n + 1)
  }

  if (today.isPending) return <Skeleton className="prp-coach-wait" />
  if (today.isError) {
    return (
      <section className="prp-deck-card prp-coach" aria-label="Today's question">
        <p>{today.error.message}</p>
        <div><Button variant="neutral" onClick={() => void today.refetch()}>Try again</Button></div>
      </section>
    )
  }

  const { question, next_due: nextDue, last_time: lastTime } = today.data
  if (!question) {
    if (!nextDue) return null
    return (
      <section className="prp-deck-card prp-coach is-done" aria-label="Today's question">
        <p>Done for today. Next one {formatDate(nextDue, "weekday")}.</p>
        <Button variant="neutral" onClick={another}>Another question</Button>
      </section>
    )
  }

  return (
    <section className="prp-deck-card prp-coach" aria-label="Today's question" aria-live="polite">
      <p className="prp-coach-question">{question.text}</p>
      {review ? (
        <Review token={token} review={review} answer={answer} onAgain={() => setReview(null)} onAnother={another} />
      ) : (
        <form
          className="prp-coach-form"
          onSubmit={(e) => {
            e.preventDefault()
            submit.mutate(question.id)
          }}
        >
          {lastTime ? <p className="prp-coach-note">Last time: {lastTime.fix}</p> : null}
          <textarea
            className="tm-input prp-coach-answer"
            aria-label="Your answer"
            placeholder="Answer as you would say it"
            value={answer}
            maxLength={4000}
            onChange={(e) => setAnswer(e.target.value)}
          />
          {submit.isError ? <p role="alert" className="prp-coach-error">{submit.error.message}</p> : null}
          <div>
            <Button type="submit" variant="outline" loading={submit.isPending} disabled={!answer.trim()}>
              Submit answer
            </Button>
          </div>
        </form>
      )}
    </section>
  )
}

function Review({ token, review, answer, onAgain, onAnother }: {
  token: string
  review: CoachReview
  answer: string
  onAgain: () => void
  onAnother: () => void
}) {
  // One lead button, and it follows the answer: weak, try again; otherwise, move on.
  const weak = review.verdict === "weak"
  const again = <Button variant={weak ? "outline" : "neutral"} onClick={onAgain}>Answer again</Button>
  return (
    <div className="prp-coach-form">
      <div className="prp-coach-verdict">
        <b data-verdict={review.verdict}>{VERDICT[review.verdict]}</b>
        <span className="prp-coach-note">Back {formatDate(review.next_due, "weekday")}</span>
      </div>
      <ul className="prp-coach-marks">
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
      {review.better ? <p className="prp-coach-better">{review.better}</p> : null}
      <div className="prp-coach-actions">
        {weak ? again : null}
        {review.cards.map((card) =>
          card.kind === "save_story" ? (
            <SaveStory key={card.kind} token={token} card={card} answer={answer} />
          ) : (
            <Button key={card.href} variant="neutral" nativeButton={false} render={<Link href={card.href} />}>
              {card.title}
            </Button>
          ),
        )}
        <Button variant={weak ? "neutral" : "outline"} onClick={onAnother}>Another question</Button>
        {weak ? null : again}
      </div>
    </div>
  )
}

function SaveStory({ token, card, answer }: { token: string; card: CoachStoryCard; answer: string }) {
  const queryClient = useQueryClient()
  const save = useMutation({
    mutationFn: () => coach.saveStory(token, card, answer),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: dataKeys.prepLadder() })
      if (card.job_id) void queryClient.invalidateQueries({ queryKey: ["jd-coverage", card.job_id] })
    },
  })
  return (
    <>
      <Button variant="neutral" loading={save.isPending} disabled={save.isSuccess} onClick={() => save.mutate()}>
        {save.isSuccess ? "Story saved" : card.title}
      </Button>
      {save.isError ? <p role="alert" className="prp-coach-error">{save.error.message}</p> : null}
    </>
  )
}
