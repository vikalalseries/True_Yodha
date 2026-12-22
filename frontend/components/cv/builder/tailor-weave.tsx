/**
 * TailorWeave — "Tailor with Mentor" for one job.
 *
 * Step 1 ("start"): Showcase Picker — every non-empty subsection on the CV,
 * solid blue when selected, neutral when deselected (hides on this job's CV
 * only, Master CV untouched), with live 1-page fit guidance.
 * Step 2a ("claims"): one-tap answers to the claims only the owner can settle
 * (signed or a proposal? whose target?), asked once — tailoring keeps to them.
 * Step 2b ("interview"): Skippable quick JD gap picks with Recommended options.
 * Step 3 ("review"): Per-section red/green diff review with inline bullet
 * editing, `+ Keep on CV` rescue for dropped bullets, and 1-click `Take all`.
 */
"use client"

import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import { createPortal } from "react-dom"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { MyroMark } from "@/components/myro-mark"
import { Button } from "@/components/ui/button"
import { cv as cvApi, type CVStructured, type WeaveInterviewResponse, type WeaveProposal } from "@/lib/api"
import { interviewActions } from "@/lib/cv/interview-actions"
import {
  buildShowcaseItems,
  estimateShowcaseFit,
  loomRolesFromShowcase,
  scopeFromShowcase,
  type ShowcaseItem,
} from "@/lib/cv/weave-showcase"
import { weaveWaitVerdict } from "@/lib/cv/weave-wait"
import { useRunWait } from "@/lib/hooks/use-run-wait"
import { runOutcomeUnseen } from "@/lib/run-wait"
import { buildSteps, firstUndecidedStep } from "@/lib/cv/weave-steps"
import { useXPStore } from "@/store/xpStore"
import { Icon } from "./icons"
import { MentorThinking, WeaveLoom } from "./mentor-thinking"
import { TailorClaims } from "./tailor-claims"
import { TailorInterview, type InterviewDraftState } from "./tailor-interview"
import { useWeaveLanding } from "./use-weave-landing"
import { WeaveReview } from "./weave-review"
import { WeaveShowcasePicker } from "./weave-showcase-picker"
import { FullJdPanel } from "./word-diff-view"

type Act = "loom" | "claims" | "interview" | "start" | "review"

function upsertAnswer(
  prev: { requirement: string; text: string }[],
  requirement: string,
  text: string,
): { requirement: string; text: string }[] {
  const rest = prev.filter(a => a.requirement !== requirement)
  return [...rest, { requirement, text }]
}

interface TailorWeaveProps {
  token: string
  jobId: string
  company: string
  jobTitle: string
  jdText?: string
  cv: CVStructured
  hiddenItems: Set<string>
  onSetItemsHidden: (iids: string[], hide: boolean) => void
  loomRoles?: string[]
  /** Playground coverage has a result — interview may share that cache. */
  coverageSettled: boolean
  coverageFailed?: boolean
  onRetryCoverage?: () => void
  /** Opened from `✓ Tailored` in the header to re-coordinate sections. */
  recoordinate?: boolean
  /** What the paper says today — shown as the "was" on the extras card. */
  currentSummary?: string
  currentSkillsLine?: string
  onApplied: (versionId: number) => void
  onClose: () => void
}

export function TailorWeave({
  token, jobId, company, jobTitle, jdText = "",
  cv, hiddenItems, onSetItemsHidden, loomRoles,
  coverageSettled, coverageFailed = false, onRetryCoverage,
  recoordinate = false,
  currentSummary = "", currentSkillsLine = "",
  onApplied, onClose,
}: TailorWeaveProps) {
  const [act, setAct] = useState<Act>("start")
  const [forcePicker, setForcePicker] = useState(recoordinate)
  const [error, setError] = useState<string | null>(null)
  const [proposal, setProposal] = useState<WeaveProposal | null>(null)
  const [stale, setStale] = useState(false)
  const [jdOpen, setJdOpen] = useState(false)
  const applyXpChange = useXPStore(s => s.applyXpChange)
  const weaveStarted = useRef(false)
  const seeded = useRef(false)

  const [qIdx, setQIdx] = useState(0)
  const [probe, setProbe] = useState<string | null>(null)
  const [answers, setAnswers] = useState<{ requirement: string; text: string }[]>([])
  const [draftsByIdx, setDraftsByIdx] = useState<Record<number, InterviewDraftState>>({})

  const showcaseItems = useMemo(() => buildShowcaseItems(cv, hiddenItems), [cv, hiddenItems])
  const showcaseFit = useMemo(() => estimateShowcaseFit(cv, hiddenItems), [cv, hiddenItems])
  const showcaseScope = useMemo(() => scopeFromShowcase(showcaseItems), [showcaseItems])
  const selectedSectionCount = showcaseFit.selectedCount

  const steps = useMemo(() => buildSteps(proposal), [proposal])
  const landing = useWeaveLanding({ token, jobId, steps, hiddenItems, onApplied })

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        if (jdOpen) setJdOpen(false)
        else onClose()
      }
    }
    window.addEventListener("keydown", onKey)
    return () => window.removeEventListener("keydown", onKey)
  }, [onClose, jdOpen])

  const existing = useQuery({
    queryKey: ["cv-weave", jobId],
    queryFn: () => cvApi.weave.get(token, jobId),
    staleTime: 30_000,
    retry: false,
  })

  const currentProposal = existing.data?.purchased && existing.data.proposal && !existing.data.stale
    ? existing.data.proposal
    : null
  const staleDraft = Boolean(existing.data?.purchased && existing.data.stale)
  const weavingNow = Boolean(existing.data?.weaving)

  const existingUndecided = useMemo(() => {
    if (!currentProposal) return false
    const built = buildSteps(currentProposal)
    const at = firstUndecidedStep(built, {
      decidedRoles: existing.data?.decided_roles ?? [],
      extrasDecided: Boolean(existing.data?.extras_decided),
    })
    return at < built.length
  }, [currentProposal, existing.data])

  const alreadyTailored = Boolean(recoordinate || (currentProposal && !existingUndecided))

  const waitFailed = useCallback(() => setError("Mentor couldn't finish this draft."), [])
  const wait = useRunWait({
    token, jobId, entry: "cv-weave", action: "cv_weave",
    read: () => cvApi.weave.get(token, jobId),
    verdict: weaveWaitVerdict,
    onFailed: waitFailed,
  })
  const startWait = wait.start

  useEffect(() => {
    if (forcePicker || seeded.current || !existing.isSuccess || !currentProposal || !existingUndecided) return
    seeded.current = true
    setProposal(currentProposal)
    setStale(false)
    landing.seed({
      steps: buildSteps(currentProposal),
      acceptedRoles: existing.data.accepted_roles ?? [],
      decidedRoles: existing.data.decided_roles ?? [],
      extrasDecided: Boolean(existing.data.extras_decided),
    })
    setAct("review")
  }, [forcePicker, existing.isSuccess, currentProposal, existingUndecided, existing.data, landing])

  const interview = useQuery({
    queryKey: ["cv-weave-interview", jobId],
    queryFn: () => cvApi.weave.interview(token, jobId),
    enabled: coverageSettled && !coverageFailed && existing.isFetched
      && !alreadyTailored && !existingUndecided && !weavingNow && act !== "review",
    staleTime: 60_000,
    retry: false,
  })
  const questions = interview.data?.questions ?? []
  const claims = interview.data?.claims ?? []
  const queryClient = useQueryClient()

  /** Each answer is kept on its own; a claim answered is dropped from this
   *  interview so a reopen never asks it again. */
  const saveClaims = useMutation({
    mutationFn: (picked: Record<string, string>) =>
      Promise.all(Object.entries(picked).map(([key, answer]) => cvApi.weave.claim(token, { key, answer }))),
    onSettled: (_res, _err, picked) => {
      queryClient.setQueryData<WeaveInterviewResponse>(["cv-weave-interview", jobId], prev =>
        prev ? { ...prev, claims: (prev.claims ?? []).filter(c => !(c.key in picked)) } : prev)
      openJdQuestions()
    },
  })

  const runWeave = useMutation({
    mutationFn: (opts: {
      refresh: boolean
      force?: boolean
      answersOverride?: { requirement: string; text: string }[]
    }) =>
      cvApi.weave.run(token, jobId, opts.answersOverride ?? answers, {
        refresh: opts.refresh,
        force: opts.force,
        selectedRoles: showcaseScope.selectedRoles,
        selectedProjects: showcaseScope.selectedProjects,
        includeSummary: showcaseScope.includeSummary,
        includeSkillsLine: showcaseScope.includeSkillsLine,
      }),
    onMutate: () => { setError(null); setJdOpen(false); setAct("loom") },
    onSuccess: res => {
      weaveStarted.current = false
      if (res.new_coin_balance != null && !res.cached) {
        applyXpChange({ newBalance: res.new_coin_balance, action: "cv_weave" })
      }
      setProposal(res.proposal)
      setStale(res.stale)
      setForcePicker(false)
      seeded.current = true
      landing.reset()
      setAct("review")
    },
    onError: (e: Error) => {
      setAct("loom")
      if (runOutcomeUnseen(e)) startWait()
      else setError(e.message)
    },
  })

  const bankAnswer = useMutation({
    mutationFn: (body: { requirement: string; answer: string; final: boolean }) =>
      cvApi.weave.answer(token, { requirement: body.requirement, answer: body.answer, jobId, final: body.final }),
  })

  useEffect(() => {
    if (act === "review") return
    if (weavingNow) {
      if (!weaveStarted.current) {
        weaveStarted.current = true
        startWait()
        setAct("loom")
      }
      return
    }
    if (coverageFailed) {
      setError("Could not read this job. Retry from here.")
      setAct("loom")
    }
  }, [weavingNow, coverageFailed, act, startWait])

  const loomLines = useMemo(() => {
    const chosen = loomRolesFromShowcase(showcaseItems)
    const fallback = (loomRoles ?? []).map(r => r.trim()).filter(Boolean)
    const uniqueRoles = Array.from(new Set(chosen.length > 0 ? chosen : fallback))
    return [
      "Reading the job's language",
      "Matching your banked stories",
      ...uniqueRoles.slice(0, 6).map(r => `Weaving ${r}`),
      "Checking every number survives",
    ]
  }, [showcaseItems, loomRoles])

  function handleToggleShowcase(item: ShowcaseItem) {
    onSetItemsHidden(item.itemIds, item.selected)
  }

  function openQuestionsFromStart() {
    if (claims.length > 0) {
      setJdOpen(false)
      setAct("claims")
      return
    }
    openJdQuestions()
  }

  function openJdQuestions() {
    if (questions.length === 0) {
      pressStart()
      return
    }
    setProbe(null)
    setJdOpen(false)
    setQIdx(0)
    setAct("interview")
  }

  /** Tailor with the answers banked so far — saving any checked picks or draft
   *  on the current question first so jumping straight to tailoring never drops work. */
  function startWeave(currentText?: string, overrideAnswers?: { requirement: string; text: string }[]) {
    if (weaveStarted.current || runWeave.isPending) return
    setProbe(null)
    setJdOpen(false)
    let nextAnswers = overrideAnswers ?? answers
    const currentQ = questions[qIdx]
    const trimmed = (currentText ?? "").trim()
    if (!overrideAnswers && currentQ && trimmed.length >= 12) {
      nextAnswers = upsertAnswer(answers, currentQ.requirement, trimmed)
      setAnswers(nextAnswers)
      bankAnswer.mutate({ requirement: currentQ.requirement, answer: trimmed, final: true })
    }
    weaveStarted.current = true
    setAct("loom")
    runWeave.mutate({
      refresh: staleDraft || stale || alreadyTailored,
      force: alreadyTailored,
      answersOverride: nextAnswers,
    })
  }

  /** Step 1 direct weave button (Skip & Tailor CV now / Tailor CV now / Re-tailor selected). */
  function pressStart() {
    if (weaveStarted.current || runWeave.isPending) return
    weaveStarted.current = true
    setAct("loom")
    runWeave.mutate({
      refresh: staleDraft || stale || alreadyTailored,
      force: alreadyTailored,
    })
  }

  function advanceInterview(nextAnswers?: { requirement: string; text: string }[]) {
    setProbe(null)
    setJdOpen(false)
    if (qIdx >= questions.length - 1) startWeave(undefined, nextAnswers)
    else setQIdx(i => i + 1)
  }

  function goBackInterview() {
    setProbe(null)
    setJdOpen(false)
    if (qIdx <= 0) {
      setAct("start")
      return
    }
    setQIdx(i => i - 1)
  }

  function submitAnswer(text: string, final: boolean) {
    const q = questions[qIdx]
    if (!q || text.length < 12 || bankAnswer.isPending) return
    const nextAnswers = upsertAnswer(answers, q.requirement, text)
    bankAnswer.mutate({ requirement: q.requirement, answer: text, final }, {
      onSuccess: res => {
        if (res.follow_up && !final) { setProbe(res.follow_up); return }
        setAnswers(nextAnswers)
        advanceInterview(nextAnswers)
      },
      onError: () => {
        setAnswers(nextAnswers)
        advanceInterview(nextAnswers)
      },
    })
  }

  function retryLoom() {
    setError(null)
    weaveStarted.current = false
    if (coverageFailed) {
      setAct("start")
      onRetryCoverage?.()
    } else if (interview.isError) {
      setAct("start")
      void interview.refetch()
    } else {
      runWeave.mutate({
        refresh: staleDraft || stale || alreadyTailored,
        force: alreadyTailored,
      })
    }
  }

  const q = questions[qIdx]
  const actions = interviewActions(qIdx, questions.length)
  const headerSub = [company, jobTitle].filter(Boolean).join(" · ")
  const weavingActive = runWeave.isPending || wait.waiting || weavingNow || weaveStarted.current

  return createPortal(
    <div className="tw-backdrop" role="dialog" aria-modal="true" aria-label="Tailor with Mentor" onClick={onClose}>
      <div className="tw-modal" data-act={act} onClick={e => e.stopPropagation()}>
        <div className="cvb-modal-head cvb-gs-head">
          <div className="cvb-gs-title">
            <div className="cvb-gs-eyebrow"><MyroMark size={13} /> Tailor with Mentor</div>
            {headerSub && <div className="cvb-gs-sub">{headerSub}</div>}
          </div>
          <Button variant="neutral" size="icon-sm" onClick={onClose} aria-label="Close">
            <Icon name="x" size={15} />
          </Button>
        </div>

        <div className="tw-stage">
          {act === "loom" && (
            weavingActive || error ? (
              <>
                {weavingActive && (
                  <WeaveLoom
                    lines={loomLines}
                    settled={!error && !runWeave.isPending && !wait.waiting && !interview.isFetching && coverageSettled && !coverageFailed}
                    failed={Boolean(error)}
                  />
                )}
                {error && (
                  <div className="cvb-gs-error-card" role="alert">
                    <p className="cvb-gs-error-msg">{error}</p>
                    <div className="cvb-gs-error-actions">
                      <Button variant="neutral" size="sm" onClick={() => { setError(null); setAct("start") }}>
                        Back to sections
                      </Button>
                      <Button size="sm" onClick={retryLoom}>Retry</Button>
                    </div>
                  </div>
                )}
              </>
            ) : (
              <div className="cvb-gs-working" role="status" aria-live="polite">
                <MentorThinking size={32} />
                <div className="cvb-gs-working-copy">
                  <div className="cvb-gs-working-title">Checking what this role asks for…</div>
                  <div className="cvb-gs-working-sub">Matching your CV lines and saved stories against this job.</div>
                </div>
              </div>
            )
          )}

          {act === "claims" && claims.length > 0 && (
            <TailorClaims
              claims={claims}
              saving={saveClaims.isPending}
              nextLabel={questions.length > 0 ? "Save & next" : "Save & tailor CV"}
              onSave={picked => saveClaims.mutate(picked)}
              onSkip={openJdQuestions}
              onBack={() => setAct("start")}
            />
          )}

          {act === "interview" && q && (
            jdOpen && jdText.trim() ? (
              <FullJdPanel
                jobTitle={jobTitle || "This role"}
                company={company || null}
                jdText={jdText}
                terms={[q.requirement]}
                backLabel="Back to question"
                onBack={() => setJdOpen(false)}
              />
            ) : (
              <TailorInterview
                key={qIdx}
                question={q}
                index={qIdx}
                total={questions.length}
                selectedSectionCount={selectedSectionCount}
                banking={bankAnswer.isPending}
                skipLabel={actions.skipLabel}
                weaveNowLabel={actions.weaveNowLabel ?? undefined}
                onWeaveNow={actions.weaveNowLabel ? currentText => startWeave(currentText) : undefined}
                onBack={goBackInterview}
                backLabel={qIdx === 0 ? "Back to sections" : "Back"}
                hasFullJd={Boolean(jdText.trim())}
                onOpenJd={() => setJdOpen(true)}
                initialState={draftsByIdx[qIdx]}
                onStateChange={s => setDraftsByIdx(prev => ({ ...prev, [qIdx]: s }))}
                probe={probe}
                onSubmit={submitAnswer}
                onSkip={() => advanceInterview()}
              />
            )
          )}

          {act === "start" && (
            <WeaveShowcasePicker
              company={company}
              items={showcaseItems}
              fit={showcaseFit}
              questionCount={questions.length + claims.length}
              interviewLoading={!coverageSettled || interview.isFetching}
              alreadyTailored={alreadyTailored}
              weaving={runWeave.isPending}
              onToggleItem={handleToggleShowcase}
              onNextQuestions={openQuestionsFromStart}
              onTailorNow={pressStart}
              onClose={onClose}
            />
          )}

          {act === "review" && proposal && (
            <WeaveReview
              doubt={proposal.doubt ?? ""}
              pitch={proposal.pitch ?? ""}
              steps={steps}
              idx={landing.idx}
              originals={landing.originals}
              editedByRole={landing.editedByRole}
              keptDroppedByRole={landing.keptDroppedByRole}
              editedSummary={landing.editedSummary}
              editedSkillsLine={landing.editedSkillsLine}
              currentSummary={currentSummary}
              currentSkillsLine={currentSkillsLine}
              error={error ?? landing.error}
              saving={landing.saving}
              onToggleOriginal={landing.toggleOriginal}
              onEditBullet={landing.editBullet}
              onToggleKeepDropped={landing.toggleKeepDropped}
              onEditSummary={landing.setEditedSummary}
              onEditSkillsLine={landing.setEditedSkillsLine}
              onEditSections={() => { setForcePicker(true); setAct("start") }}
              onDecide={landing.decide}
              onTakeAll={landing.takeAll}
              onBack={landing.undoLast}
              onDone={onClose}
            />
          )}
        </div>
      </div>
    </div>,
    document.body,
  )
}
