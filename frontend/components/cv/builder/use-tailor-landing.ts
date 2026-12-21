/**
 * Playground adapter for Tailor Order landing.
 *
 * Header, ?mentor=1, the Skills-map row, and the first visit to a job whose
 * CV was never tailored (autoOpens, once per job per browser) all enter here.
 * The step machine stays in tailor-order.ts — this file only fetches
 * the facts and opens the overlay landingStep named.
 */
"use client"

import { useEffect, useRef, useState } from "react"
import { useQuery } from "@tanstack/react-query"
import { cv as cvApi, emitLoopStep } from "@/lib/api"
import {
  autoOpens,
  factsFromGet,
  landingStep,
  overlayFor,
  willCharge,
  type TailorOverlay,
} from "@/lib/cv/tailor-order"


// Per job, per browser: this person was already shown Mentor on arrival.
// Storage can be blocked; then it simply opens again on the next visit.
const autoKey = (jobId: string) => `myro-mentor-auto:${jobId}`

function seenAuto(jobId: string): boolean {
  try {
    return localStorage.getItem(autoKey(jobId)) === "1"
  } catch {
    return false
  }
}

function markAuto(jobId: string) {
  try {
    localStorage.setItem(autoKey(jobId), "1")
  } catch {
    /* storage blocked — opens again next visit, which is the safe side */
  }
}

export function useTailorLanding(opts: {
  token: string
  jobId: string
  closableGaps: number | null
  mentorRequested: boolean
  /** `?gaps=1[&focus=…]`: a Preparation room's step 1 asked for the gaps
   *  session itself (ONE_PREP P6) — the same session, a second door. */
  gapsRequested?: { focus: string | null } | null
  /** Auto-open Mentor once on first visit to an untailored job (desktop default).
   *  Phones pass false so Tailor with Mentor stays strictly tap-to-open. */
  autoOpen?: boolean
}) {
  const weaveGet = useQuery({
    queryKey: ["cv-weave", opts.jobId],
    queryFn: () => cvApi.weave.get(opts.token, opts.jobId),
    staleTime: 30_000,
  })
  const facts = factsFromGet(weaveGet.data, opts.closableGaps)
  const step = landingStep(facts)
  const ready =
    weaveGet.isSuccess &&
    (facts.proposal === "stale" || !facts.acceptComplete || opts.closableGaps !== null)

  const [overlay, setOverlay] = useState<TailorOverlay>(null)
  const [focusGap, setFocusGap] = useState<string | null>(null)
  // The overlay was opened by a press on a control that showed the price.
  // Only then may it start a charged weave by itself (openingRun).
  const [pricedPress, setPricedPress] = useState(false)
  // Re-opened after tailoring settled so the user can toggle active CV sections
  // for free or explicitly re-tailor their selection (D6).
  const [recoordinate, setRecoordinate] = useState(false)
  const mentorOpened = useRef(false)
  // A room's door names the gaps session directly; it opens once, before any
  // Mentor auto-open could pick another overlay. Not before the coverage is in:
  // the session latches the score it opened on, and the door opening on the
  // pre-coverage 0 drew "0% ↑ 49" for a climb nobody made.
  const gapsOpened = useRef(false)
  const gapsFocus = opts.gapsRequested ? opts.gapsRequested.focus : undefined
  const scoreKnown = ready && opts.closableGaps !== null
  useEffect(() => {
    if (gapsFocus === undefined || gapsOpened.current || !scoreKnown) return
    gapsOpened.current = true
    mentorOpened.current = true
    setFocusGap(gapsFocus)
    setPricedPress(false)
    setRecoordinate(false)
    setOverlay("gaps")
  }, [gapsFocus, scoreKnown])
  const allowAutoOpen = opts.autoOpen ?? true
  useEffect(() => {
    // A gaps link owns the landing, even while it waits for the score.
    if (mentorOpened.current || !ready || gapsFocus !== undefined) return
    // A link asked for Mentor, or this job's CV was never tailored and this
    // person has not been shown it here yet (tailor-order autoOpens).
    const auto = allowAutoOpen && !opts.mentorRequested && autoOpens(facts, seenAuto(opts.jobId))
    if (!opts.mentorRequested && !auto) return
    mentorOpened.current = true
    if (auto) markAuto(opts.jobId)
    setFocusGap(null)
    setPricedPress(false)
    setRecoordinate(false)
    const next = opts.mentorRequested ? "weave" : overlayFor(step)
    if (next) emitLoopStep(opts.token, "mentor_opened", opts.jobId, auto ? "auto" : "link")
    setOverlay(next)
  }, [allowAutoOpen, opts.mentorRequested, ready, gapsFocus, step, facts, opts.token, opts.jobId])

  const weaveOpens = weaveGet.isSuccess && !(facts.proposal === "current" && facts.acceptComplete)
  const tailored = Boolean(weaveGet.isSuccess && facts.proposal === "current" && facts.acceptComplete)
  // Keep the header Tailor control always visible (D6): before tailoring it
  // launches Step 1 Showcase Picker; once tailored it re-opens the picker so
  // users can toggle sections on/off for free or re-tailor.
  const showLead = true
  const leadCharges = ready && willCharge(step)

  return {
    overlay,
    focusGap,
    pricedPress,
    recoordinate,
    tailored,
    showLead,
    onHeader: () => {
      setFocusGap(null)
      setPricedPress(leadCharges || !tailored)
      setRecoordinate(tailored)
      emitLoopStep(opts.token, "mentor_opened", opts.jobId, "cv_header")
      setOverlay("weave")
    },
    openGapsMap: (requirement?: string) => {
      setFocusGap(requirement ?? null)
      setRecoordinate(false)
      setOverlay("gaps")
    },
    // An empty first deck has nothing to accept. Open the weave offer.
    // The person runs it; this does not.
    // Absent once the weave is finished: its review closes itself when every
    // line is decided, so a hand-off there shut the session with nothing on
    // screen. The session then walks its own deck instead.
    openWeave: weaveOpens ? () => {
      setFocusGap(null)
      setPricedPress(false)
      setRecoordinate(false)
      setOverlay("weave")
    } : undefined,
    close: () => {
      setOverlay(null)
      setFocusGap(null)
      setRecoordinate(false)
    },
    refresh: () => { void weaveGet.refetch() },
  }
}
