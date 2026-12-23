"use client"

/**
 * LevelPractice — one level's set, run inside its step-2 row
 * (ARCHITECTURE_ONE_PREP.md P2).
 *
 * Step 2 used to say "You're L1 · this job asks L3" and then send the person to
 * /practice to do the thing the room was asking for. The set now runs where
 * the ask is: the same ten questions, the same grading (`set-result.ts`), the
 * same `Results`. A pass writes `skill_assessed_level` on the server, so every
 * room that asks for this skill shows the new level on its next ladder read —
 * the carry the room's band promises.
 *
 * The set is started by taxonomy key and carries the room's job, so practice in
 * a room is countable (`quiz_attempts.job_id`).
 *
 * The first person to press Practice on a skill has its questions written there
 * and then (#80); the row says so and the quiz opens in place when they land.
 */

import * as React from "react"
import { useRouter } from "next/navigation"
import { useQueryClient } from "@tanstack/react-query"
import { upskilling } from "@/lib/api"
import { ApiError } from "@/lib/api-error"
import { dataKeys } from "@/lib/domain-data"
import { useParticleMoment } from "@/components/particle"
import { Button } from "@/components/ui/button"
import { QuizRunner } from "@/components/skills/upskilling/quiz-runner"
import { Results } from "@/components/skills/upskilling/results"
import { PROFICIENCY } from "@/components/skills/upskilling/proficiency"
import { answerPayload, resultOf, servedSet, type ServedSet } from "@/components/skills/upskilling/set-result"
import type { ResultModel } from "@/components/skills/upskilling/types"
import { Spinner } from "@/components/ui/spinner"
import { waitForDrill } from "./drill-wait"
import "@/components/skills/upskilling/upskilling.css"

type Phase =
  | { kind: "starting"; level: number }
  | { kind: "building"; level: number }
  | { kind: "quiz"; set: ServedSet }
  | { kind: "results"; result: ResultModel }
  /** `retry` is the level to press again, or null when pressing cannot help. */
  | { kind: "stopped"; message: string; retry: number | null }

export function LevelPractice({
  token,
  skillKey,
  skillName,
  level,
  jobId,
  onClose,
}: {
  token: string
  skillKey: string
  skillName: string
  /** The level to start at: the next one above what the person holds. */
  level: number
  /** The job room this runs in; null in the target-role room. */
  jobId: string | null
  onClose: () => void
}) {
  const router = useRouter()
  const queryClient = useQueryClient()
  const fireMoment = useParticleMoment()
  const [phase, setPhase] = React.useState<Phase>({ kind: "starting", level })

  // One wait at a time: a new start, or leaving the row, ends the last one.
  // `here` is set by the mount as well as cleared by the unmount: development
  // mounts twice, and a wait cancelled by the first pass never opened the quiz.
  const here = React.useRef(false)
  const run = React.useRef(0)
  React.useEffect(() => {
    here.current = true
    return () => { here.current = false }
  }, [])

  const start = React.useCallback(async (next: number) => {
    const mine = ++run.current
    const left = () => !here.current || run.current !== mine
    const failed = { kind: "stopped", message: "This drill didn’t finish building.", retry: next } as const
    setPhase({ kind: "starting", level: next })
    try {
      let res = await upskilling.startSet(token, skillKey, next, jobId)
      if ("building" in res) {
        const { skill_id: skillId } = res
        setPhase({ kind: "building", level: next })
        const outcome = await waitForDrill(
          async () => (await upskilling.drillState(token, skillId, next)).state,
          left,
        )
        if (outcome === "left") return
        if (outcome === "failed") return setPhase(failed)
        res = await upskilling.startSet(token, skillKey, next, jobId)
      }
      if (left()) return
      if ("building" in res) return setPhase(failed)
      setPhase({ kind: "quiz", set: servedSet(skillName, next, res) })
    } catch (error) {
      if (left()) return
      // The server says why in words a person can read: no five-level drill for
      // this skill, or no more new ones today. Neither changes by pressing again.
      const final = error instanceof ApiError && (error.status === 409 || error.status === 429)
      setPhase({
        kind: "stopped",
        message: error instanceof Error && error.message ? error.message : failed.message,
        retry: final ? null : next,
      })
    }
  }, [token, skillKey, skillName, jobId])

  // Opening the row draws ONE set. Starting writes a `quiz_attempts` row, and a
  // development double-run of this effect drew two (seen 2026-11-28: two
  // attempts 0.4 ms apart). The ref survives that re-run; a new level asked for
  // by the row starts a new set.
  const drawnFor = React.useRef<number | null>(null)
  React.useEffect(() => {
    if (drawnFor.current === level) return
    drawnFor.current = level
    void start(level)
  }, [start, level])

  async function submit(answers: Array<number | null>, elapsedSeconds: number) {
    if (phase.kind !== "quiz") return
    const set = phase.set
    try {
      const res = await upskilling.submitSet(
        token, set.setId, answerPayload(set.questions, answers), set.idempotencyKey,
      )
      setPhase({ kind: "results", result: resultOf(set, res, answers, elapsedSeconds) })
      if (res.tokens_awarded > 0) {
        window.setTimeout(() => fireMoment({ intensity: 1.5 }), 240)
      }
      if (res.passed) {
        // Every room's rung for this skill, the role room and the practice ladder.
        void queryClient.invalidateQueries({ queryKey: dataKeys.prepLadder() })
        void queryClient.invalidateQueries({ queryKey: dataKeys.careerSkillPath() })
        void queryClient.invalidateQueries({ queryKey: dataKeys.upskillingSkills() })
      }
    } catch {
      setPhase({ kind: "stopped", message: "Couldn’t grade this set. Check your connection and start it again.", retry: phase.set.level })
    }
  }

  if (phase.kind === "starting") {
    return <p className="prp-quiet">Drawing ten L{phase.level} questions…</p>
  }
  if (phase.kind === "building") {
    return (
      <p className="prp-level-building" role="status">
        <Spinner role="presentation" aria-label={undefined} aria-hidden />
        Building your L{phase.level} drill
      </p>
    )
  }
  if (phase.kind === "stopped") {
    const { message, retry } = phase
    return (
      <div className="prp-level-stopped" role="status">
        <p className="prp-quiet">{message}</p>
        <span className="prp-level-stopped-actions">
          {retry !== null ? (
            <Button variant="neutral" size="sm" onClick={() => void start(retry)}>Try again</Button>
          ) : null}
          <Button variant="ghost" size="sm" onClick={onClose}>Close</Button>
        </span>
      </div>
    )
  }
  if (phase.kind === "quiz") {
    return (
      <QuizRunner
        title={`${skillName} · Level ${phase.set.level}`}
        subtitle={`${PROFICIENCY[phase.set.level]} · clear 8/10 to earn`}
        questions={phase.set.questions}
        onSubmit={submit}
        onExit={onClose}
      />
    )
  }
  const { result } = phase
  return (
    <Results
      result={result}
      backLabel="Back to levels"
      onBackToSkills={onClose}
      onPracticeAgain={() => void start(result.level)}
      onNextLevel={() => void start(result.nextLevel)}
      onImproveCv={(href) => router.push(href)}
    />
  )
}
