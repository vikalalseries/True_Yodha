/**
 * GapSession — Tailor with Mentor (Gap-driven CV tailoring).
 *
 * A gap is one of three things and gets the one honest move:
 *   • latent  — you did it, your words don't show it → surface it on its bullet
 *   • shallow — JD wants L4, your CV shows L2 → surface ONE notch (if you can
 *               evidence it), earn the rest in practice
 *   • absent  — you've never done it → tracked in your Preparation Room, never fabricated
 * Plus the flywheel: once practice proves a level the CV doesn't show yet, the
 * session offers to claim it.
 */
"use client"

import Link from "next/link"
import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import { createPortal } from "react-dom"
import {
  cv as cvApi,
  type BelowLevelCard,
  type GapPlanResponse,
  type HostBulletCard,
  type UpgradeOffer,
} from "@/lib/api"
import { useStreamingText, type StreamEvent } from "@/lib/hooks/use-streaming-text"
import { Button } from "@/components/ui/button"
import { Icon } from "./icons"
import { MyroMark } from "@/components/myro-mark"
import { MentorThinking } from "./mentor-thinking"
import { FullJdPanel, InlineWordDiff, JdProofBlock } from "./word-diff-view"
import { extractClientExcerpts, hasVisibleChange } from "@/lib/cv/word-diff"
import { gapCardMatches } from "@/lib/cv/gap-focus"
import { prepHref } from "@/lib/prep-href"
import { ApiError } from "@/lib/api-error"
import type { AsksProved } from "./match-score"

/** One line a surfacing rewrote: the CV bullet before, and Mentor's version. */
export interface SurfacedLine {
  oldText: string
  newText: string
}

interface SavedDraft {
  proposed: string
  rationale: string | null
  version: number
}

interface GapSessionProps {
  token: string
  jobId: string
  /** The job's asks this CV proves, owned by the playground; climbs as
   *  surfacings land. Null until coverage lands: no meter then. */
  proof: AsksProved | null
  /** Called after each accepted surfacing so the parent refetches the count. */
  onApplied: (surfaced?: SurfacedLine) => void
  onClose: () => void
  /** Skills-map row: close this requirement only. Header landing walks the deck. */
  focusRequirement?: string | null
  /** null while the versions read is out. True when this job has no document yet. */
  firstLanding: boolean | null
  /** Nothing on the CV to rewrite: a first landing with an empty deck, or a
   *  clicked row with no card. Opens the weave offer. */
  onNothingToWalk?: () => void
  /** A plan already in hand. Omitted, the session reads it. */
  plan?: GapPlanResponse
  /** Full JD text fallback from the playground when plan lacks job_description. */
  jdText?: string
  /** Job header metadata known before gap-plan resolves so the shell never jumps. */
  company?: string
  jobTitle?: string
  /** Climb floor (asks proved). Omitted, the count at the first read. */
  startProved?: number
  /** Accepts already counted. The live session starts at 0 and counts from Accept. */
  accepted?: number
}

type DeckCard =
  | ({ kind: "latent" } & HostBulletCard)
  | ({ kind: "shallow" } & BelowLevelCard)

type CardPhase = "intro" | "asking" | "proposing" | "diff" | "resolved" | "error"

const SESSION_BATCH = 5
const FIRST_LANDING_CARDS = 3

const SURFACE_STEPS = [
  "Reading what the job asks for",
  "Weaving it naturally into your CV line",
  "Checking every number and client survives",
]

export interface GapLoadFailure {
  message: string
  /** False when asking again cannot change the answer (the job is gone). */
  retryable: boolean
}

/** A saved job Myro has since delisted answers 404 for ever: say so, offer no retry. */
export function gapLoadFailure(err: unknown): GapLoadFailure {
  if (err instanceof ApiError && err.status === 404) {
    return { message: "This job is no longer listed, so there are no gaps to read.", retryable: false }
  }
  return { message: "Couldn't read your gaps. Try again.", retryable: true }
}

export function GapSession({
  token, jobId, proof, onApplied, onClose, focusRequirement = null,
  firstLanding, onNothingToWalk, plan: givenPlan, jdText: fallbackJd = "",
  company: fallbackCompany = "", jobTitle: fallbackJobTitle = "",
  startProved: givenStart, accepted = 0,
}: GapSessionProps) {
  const [plan, setPlan] = useState<GapPlanResponse | null>(givenPlan ?? null)
  const [loadErr, setLoadErr] = useState<GapLoadFailure | null>(null)
  const [idx, setIdx] = useState<number | null>(null)
  const [jdOpen, setJdOpen] = useState(false)
  // Per-card outcomes & saved drafts so navigating Back or clicking a progress
  // segment never loses a draft Mentor already wrote.
  const [outcomes, setOutcomes] = useState<Record<number, "surfaced" | "skipped">>(() => {
    const seed: Record<number, "surfaced" | "skipped"> = {}
    for (let i = 0; i < accepted; i += 1) seed[i] = "surfaced"
    return seed
  })
  const [drafts, setDrafts] = useState<Record<number, SavedDraft>>({})

  const [startProved, setStartProved] = useState<number | null>(givenStart ?? proof?.proved ?? null)
  useEffect(() => {
    if (startProved == null && proof) setStartProved(proof.proved)
  }, [proof, startProved])
  const [revealed, setRevealed] = useState(SESSION_BATCH)

  const openedFirst = useRef<boolean | null>(null)
  if (openedFirst.current === null && firstLanding !== null) openedFirst.current = firstLanding
  const isFirst = openedFirst.current
  const handed = useRef(false)
  const surfaced = useMemo(
    () => Object.values(outcomes).filter(o => o === "surfaced").length,
    [outcomes],
  )

  const load = useCallback(async () => {
    setLoadErr(null)
    try {
      setPlan(await cvApi.gapPlan(token, jobId))
    } catch (err) {
      setLoadErr(gapLoadFailure(err))
    }
  }, [token, jobId])

  useEffect(() => {
    if (givenPlan) return
    void load()
  }, [load, givenPlan])

  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (e.key === "Escape") {
        if (jdOpen) setJdOpen(false)
        else onClose()
      }
    }
    window.addEventListener("keydown", onKey)
    return () => window.removeEventListener("keydown", onKey)
  }, [onClose, jdOpen])

  const deck = useMemo<DeckCard[]>(() => {
    if (!plan) return []
    const latent: DeckCard[] = plan.host_bullet_cards.map(c => ({ kind: "latent", ...c }))
    const shallow: DeckCard[] = plan.below_level_cards
      .filter(c => c.host)
      .map(c => ({ kind: "shallow", ...c }))
    const ordered = [...latent, ...shallow].sort((a, b) => a.order - b.order)
    if (isFirst !== true || focusRequirement) return ordered
    return [
      ...ordered.filter(c => c.kind === "latent"),
      ...ordered.filter(c => c.kind === "shallow"),
    ].slice(0, FIRST_LANDING_CARDS)
  }, [plan, isFirst, focusRequirement])

  const practiceSkills = useMemo(() => {
    if (!plan) return []
    const below = plan.below_level_cards.filter(c => !c.host)
    return [...plan.absent_skills.map(a => ({
      skill: a.skill, display_name: a.display_name, is_primary: a.is_primary,
      reason: "absent" as const, ladder: a.ladder_max_level,
    })), ...below.map(b => ({
      skill: b.skill, display_name: b.display_name, is_primary: b.is_primary,
      reason: "shallow" as const, ladder: b.ladder_max_level,
    }))]
  }, [plan])

  const deckMatch = useMemo(() => {
    if (!focusRequirement) return -1
    return deck.findIndex(c => gapCardMatches(
      focusRequirement,
      c.kind === "latent"
        ? c.skills.flatMap(s => [s.display_name, s.skill])
        : [c.display_name, c.skill],
    ))
  }, [deck, focusRequirement])
  const startIdx = deckMatch >= 0 ? deckMatch : 0
  const focusOnly = deckMatch >= 0
  const pos = idx ?? startIdx
  const showMeter = (isFirst === false || surfaced > 0) && proof != null && startProved != null
  const fullJd = (plan?.job_description ?? "").trim() || fallbackJd.trim()
  const headerCompany = plan?.company ?? (fallbackCompany || null)
  const headerTitle = plan?.job_title ?? fallbackJobTitle

  if (loadErr) {
    return (
      <Backdrop onClose={onClose}>
        <div className="cvb-modal cvb-gs-modal" onClick={e => e.stopPropagation()}>
          <Header proof={proof} startProved={startProved} company={headerCompany} jobTitle={headerTitle} onClose={onClose} showMeter={showMeter} />
          <div className="cvb-gs-body">
            <div className="cvb-gs-error-card" role="alert">
              <p className="cvb-gs-error-msg">{loadErr.message}</p>
              <div className="cvb-gs-error-actions">
                <Button variant="neutral" size="sm" onClick={onClose}>Close</Button>
                {loadErr.retryable && <Button size="sm" onClick={() => void load()}>Try again</Button>}
              </div>
            </div>
          </div>
        </div>
      </Backdrop>
    )
  }

  if (!plan || isFirst === null) {
    return (
      <Backdrop onClose={onClose}>
        <div className="cvb-modal cvb-gs-modal" onClick={e => e.stopPropagation()}>
          <Header proof={proof} startProved={startProved} company={headerCompany} jobTitle={headerTitle} onClose={onClose} showMeter={showMeter} />
          <div className="cvb-gs-body">
            <div className="cvb-gs-working" role="status" aria-live="polite">
              <MentorThinking size={32} />
              <div className="cvb-gs-working-copy">
                <div className="cvb-gs-working-title">Checking what this role asks for…</div>
                <div className="cvb-gs-working-sub">Matching your CV lines and saved stories against this job.</div>
              </div>
            </div>
          </div>
        </div>
      </Backdrop>
    )
  }

  const handingOff = onNothingToWalk != null &&
    ((isFirst && deck.length === 0) || (focusRequirement != null && deckMatch < 0))
  if (handingOff && !handed.current) {
    handed.current = true
    queueMicrotask(() => onNothingToWalk())
  }
  if (handingOff) return null

  const walkedAll = pos >= deck.length
  const atCheckpoint = !focusOnly && !walkedAll && pos >= revealed
  const onDeck = !walkedAll && !atCheckpoint
  const card = onDeck ? deck[pos] : null
  const ticks = Math.min(revealed, deck.length)
  const activeKeywords = card
    ? card.kind === "latent"
      ? card.skills.map(s => s.display_name)
      : [card.display_name]
    : []

  const skippedIndices = deck
    .map((_, i) => i)
    .filter(i => outcomes[i] === "skipped")

  function jumpTo(target: number) {
    setJdOpen(false)
    setIdx(target)
  }
  function advance() {
    setJdOpen(false)
    if (focusOnly) { onClose(); return }
    setIdx(pos + 1)
  }
  function goBack() {
    if (pos <= 0) return
    setJdOpen(false)
    setIdx(pos - 1)
  }
  function skip() {
    setOutcomes(o => ({ ...o, [pos]: "skipped" }))
    advance()
  }
  function onResolved(surfacedLine: SurfacedLine) {
    setOutcomes(o => ({ ...o, [pos]: "surfaced" }))
    setDrafts(d => {
      const next = { ...d }
      delete next[pos]
      return next
    })
    onApplied(surfacedLine)
    advance()
  }
  function saveDraft(cardIdx: number, draft: SavedDraft | null) {
    setDrafts(prev => {
      if (!draft) {
        if (!(cardIdx in prev)) return prev
        const next = { ...prev }
        delete next[cardIdx]
        return next
      }
      return { ...prev, [cardIdx]: draft }
    })
  }
  function continueBatch() { setRevealed(r => r + SESSION_BATCH) }
  function wrapUp() { setJdOpen(false); setIdx(deck.length) }

  return (
    <Backdrop onClose={onClose}>
      <div className="cvb-modal cvb-gs-modal" onClick={e => e.stopPropagation()}>
        <Header proof={proof} startProved={startProved} company={headerCompany} jobTitle={headerTitle} onClose={onClose} showMeter={showMeter} />

        {!focusOnly && deck.length > 1 && (
          <div className="cvb-gs-progress-bar">
            <div className="cvb-gs-progress-meta">
              <span className="cvb-gs-progress-step tabnum">
                {walkedAll
                  ? `Finished · ${surfaced} of ${deck.length} surfaced`
                  : `Skill ${pos + 1} of ${deck.length}`}
              </span>
              {!walkedAll && surfaced > 0 && (
                <span className="cvb-gs-livetally" role="status">
                  <Icon name="check" size={12} stroke={3} /> {surfaced} surfaced
                </span>
              )}
            </div>
            <div className="cvb-gs-progress" role="tablist" aria-label="Skill cards">
              {Array.from({ length: ticks }, (_, i) => {
                const o = outcomes[i]
                const cls = o === "surfaced"
                  ? "surfaced"
                  : o === "skipped"
                    ? "skipped"
                    : i === pos
                      ? "active"
                      : ""
                const cardLabel = deck[i]?.kind === "latent"
                  ? deck[i].skills.map(s => s.display_name).join(", ")
                  : deck[i]?.display_name ?? `Skill ${i + 1}`
                return (
                  <Button
                    key={i}
                    variant="ghost"
                    size="sm"
                    role="tab"
                    aria-selected={i === pos}
                    aria-label={`${cardLabel}${o ? ` (${o})` : ""}`}
                    title={`${cardLabel}${o ? ` · ${o}` : ""}`}
                    className={`cvb-gs-tick${cls ? ` ${cls}` : ""}`}
                    onClick={() => jumpTo(i)}
                  />
                )
              })}
              {deck.length > revealed && <span className="cvb-gs-tick-more">+{deck.length - revealed}</span>}
            </div>
          </div>
        )}

        {focusOnly && !walkedAll && surfaced > 0 && (
          <div className="cvb-gs-livetally cvb-gs-livetally--solo" role="status">
            <Icon name="check" size={12} stroke={3} /> {surfaced} surfaced
          </div>
        )}

        <div className="cvb-gs-body">
          {jdOpen && fullJd ? (
            <FullJdPanel
              jobTitle={plan.job_title}
              company={plan.company}
              jdText={fullJd}
              terms={activeKeywords}
              backLabel="Back to skill card"
              onBack={() => setJdOpen(false)}
            />
          ) : (
            <>
              {card?.kind === "latent" && (
                <SurfaceCard
                  key={`latent-${pos}`}
                  token={token}
                  jobId={jobId}
                  card={card}
                  fullJd={fullJd}
                  initialDraft={drafts[pos]}
                  onDraftChange={d => saveDraft(pos, d)}
                  onOpenJd={() => setJdOpen(true)}
                  onBack={!focusOnly && pos > 0 ? goBack : undefined}
                  onResolved={onResolved}
                  onSkip={skip}
                />
              )}
              {card?.kind === "shallow" && (
                <ShallowCard
                  key={`shallow-${pos}`}
                  token={token}
                  jobId={jobId}
                  card={card}
                  fullJd={fullJd}
                  initialDraft={drafts[pos]}
                  onDraftChange={d => saveDraft(pos, d)}
                  onOpenJd={() => setJdOpen(true)}
                  onBack={!focusOnly && pos > 0 ? goBack : undefined}
                  onResolved={onResolved}
                  onSkip={skip}
                />
              )}
              {atCheckpoint && (
                <Checkpoint
                  resolved={surfaced}
                  remaining={deck.length - pos}
                  onContinue={continueBatch}
                  onWrap={wrapUp}
                />
              )}
              {walkedAll && (
                <ClosingPanel
                  token={token}
                  jobId={jobId}
                  resolved={surfaced}
                  totalDeck={deck.length}
                  skippedIndices={skippedIndices}
                  startProved={startProved}
                  proof={proof}
                  practiceSkills={practiceSkills}
                  upgrades={plan.upgrade_offers}
                  unmatched={focusRequirement != null && deckMatch < 0}
                  onRevisitSkipped={skippedIndices.length > 0 ? () => jumpTo(skippedIndices[0]) : undefined}
                  onApplied={onApplied}
                  onClose={onClose}
                />
              )}
            </>
          )}
        </div>
      </div>
    </Backdrop>
  )
}

// ── Header: the live match number is the climbing anchor ─────────────────────

function Header({ proof, startProved, company, jobTitle, onClose, showMeter }: {
  proof: AsksProved | null
  startProved: number | null
  company: string | null
  jobTitle: string
  onClose: () => void
  showMeter: boolean
}) {
  const sub = [company, jobTitle].filter(Boolean).join(" · ")
  return (
    <div className="cvb-modal-head cvb-gs-head">
      <div className="cvb-gs-title">
        <div className="cvb-gs-eyebrow"><MyroMark size={13} /> Tailor with Mentor</div>
        {sub && <div className="cvb-gs-sub">{sub}</div>}
      </div>
      {showMeter && proof && startProved != null && <LiveMeter proof={proof} startProved={startProved} />}
      <Button variant="neutral" size="icon-sm" aria-label="Close" onClick={onClose}>
        <Icon name="x" size={15} />
      </Button>
    </div>
  )
}

function LiveMeter({ proof, startProved }: { proof: AsksProved; startProved: number }) {
  const proved = proof.proved
  const [display, setDisplay] = useState(proved)
  const [bumped, setBumped] = useState(false)
  const prev = useRef(proved)

  useEffect(() => {
    const from = prev.current
    const to = proved
    prev.current = to
    if (from === to) { setDisplay(to); return }

    let bumpTimer: ReturnType<typeof setTimeout> | undefined
    if (to > from) {
      setBumped(true)
      bumpTimer = setTimeout(() => setBumped(false), 600)
    }

    let raf = 0
    let startTs: number | null = null
    const dur = 500
    const step = (ts: number) => {
      if (startTs === null) startTs = ts
      const p = Math.min(1, (ts - startTs) / dur)
      const eased = 1 - Math.pow(1 - p, 3)
      setDisplay(Math.round(from + (to - from) * eased))
      if (p < 1) raf = requestAnimationFrame(step)
    }
    raf = requestAnimationFrame(step)
    return () => { cancelAnimationFrame(raf); if (bumpTimer) clearTimeout(bumpTimer) }
  }, [proved])

  const gain = proved - startProved
  return (
    <div className={`cvb-gs-meter${bumped ? " bumped" : ""}`} aria-label={`${proved} of ${proof.total} asks proved`}>
      <span className="cvb-gs-meter-num tabnum">{display}<span>/{proof.total}</span></span>
      <span className="cvb-gs-meter-cap">
        asks proved{gain > 0 && <span className="cvb-gs-meter-gain"> ↑ {gain}</span>}
      </span>
    </div>
  )
}

// ── Latent: surface a hidden skill onto its host bullet ──────────────────────

function SurfaceCard({
  token, jobId, card, fullJd, initialDraft, onDraftChange, onOpenJd, onBack, onResolved, onSkip,
}: {
  token: string
  jobId: string
  card: HostBulletCard
  fullJd: string
  initialDraft?: SavedDraft
  onDraftChange: (draft: SavedDraft | null) => void
  onOpenJd: () => void
  onBack?: () => void
  onResolved: (surfaced: SurfacedLine) => void
  onSkip: () => void
}) {
  const keywords = useMemo(() => card.skills.map(s => s.display_name), [card.skills])
  const excerpts = useMemo(
    () => (card.jd_excerpts && card.jd_excerpts.length > 0
      ? card.jd_excerpts
      : extractClientExcerpts(fullJd, keywords)),
    [card.jd_excerpts, fullJd, keywords],
  )
  const {
    phase, proposed, setProposed, rationale, version, reworking, streaming,
    applying, propose, refine, accept, reset, errMsg,
  } = useRewrite(token, jobId, card.bullet_text, keywords, card, "weave", initialDraft, onDraftChange)

  return (
    <article className="cvb-gs-card">
      <div className="cvb-gs-card-top">
        <span className="cvb-gs-card-eyebrow surface">Surface a hidden skill</span>
        {fullJd && (
          <Button variant="outline" size="sm" className="cvb-gs-jd-btn" onClick={onOpenJd}>
            <Icon name="file" size={13} /> Read full JD
          </Button>
        )}
      </div>

      <h3 className="cvb-gs-card-h">
        This role looks for {keywords.map((k, i) => (
          <span key={k}><strong>{k}</strong>{i < keywords.length - 1 ? ", " : ""}</span>
        ))}.
      </h3>

      <JdProofBlock excerpts={excerpts} terms={keywords} />

      {phase !== "diff" && (
        <div className="cvb-gs-bullet-wrap">
          <div className="cvb-gs-bullet-label">Current CV line</div>
          <p className="cvb-gs-bullet">{card.bullet_text}</p>
        </div>
      )}

      {phase === "intro" && (
        <div className="cvb-gs-actions">
          {onBack && (
            <Button variant="neutral" size="sm" className="cvb-gs-back-btn" onClick={onBack}>
              <Icon name="chevron-left" size={13} /> Back
            </Button>
          )}
          <div className="cvb-gs-actions-right">
            <Button variant="neutral" size="sm" onClick={onSkip}>Skip</Button>
            <Button size="sm" onClick={() => void propose()}>
              <Icon name="check" size={13} stroke={2.5} /> Yes, I did this
            </Button>
          </div>
        </div>
      )}

      <RewriteBody
        phase={phase}
        proposed={proposed}
        onProposedChange={setProposed}
        rationale={rationale}
        version={version}
        reworking={reworking}
        streaming={streaming}
        applying={applying}
        errMsg={errMsg}
        before={card.bullet_text}
        onBack={onBack}
        onAccept={() => void accept(onResolved)}
        onDiscard={reset}
        onRetry={() => void propose()}
        onSkip={onSkip}
        onRefine={note => void refine(note)}
      />
    </article>
  )
}

// ── Shallow: surface one notch + earn the rest in practice ───────────────────

function ShallowCard({
  token, jobId, card, fullJd, initialDraft, onDraftChange, onOpenJd, onBack, onResolved, onSkip,
}: {
  token: string
  jobId: string
  card: BelowLevelCard
  fullJd: string
  initialDraft?: SavedDraft
  onDraftChange: (draft: SavedDraft | null) => void
  onOpenJd: () => void
  onBack?: () => void
  onResolved: (surfaced: SurfacedLine) => void
  onSkip: () => void
}) {
  const [anecdote, setAnecdote] = useState("")
  const anecRef = useRef<HTMLTextAreaElement>(null)
  const autoGrow = (el: HTMLTextAreaElement | null) => {
    if (!el) return
    el.style.height = "auto"
    el.style.height = `${el.scrollHeight}px`
  }
  const host = card.host!
  const keywords = useMemo(() => [card.display_name], [card.display_name])
  const excerpts = useMemo(
    () => (card.jd_excerpts && card.jd_excerpts.length > 0
      ? card.jd_excerpts
      : extractClientExcerpts(fullJd, keywords)),
    [card.jd_excerpts, fullJd, keywords],
  )
  const {
    phase, proposed, setProposed, rationale, version, reworking, streaming,
    applying, propose, refine, accept, reset, errMsg,
  } = useRewrite(token, jobId, host.bullet_text, keywords, host, undefined, initialDraft, onDraftChange)

  return (
    <article className="cvb-gs-card">
      <div className="cvb-gs-card-top">
        <span className="cvb-gs-card-eyebrow deepen">Deepen a skill</span>
        <div className="cvb-gs-card-top-right">
          {card.ladder_max_level > 0 && (
            <Button variant="ghost" size="sm" nativeButton={false} render={<Link href={prepHref({ jobId, skill: card.skill })} target="_blank" rel="noopener noreferrer" />}>
              Practice L{card.required_level} ↗
            </Button>
          )}
          {fullJd && (
            <Button variant="outline" size="sm" className="cvb-gs-jd-btn" onClick={onOpenJd}>
              <Icon name="file" size={13} /> Read full JD
            </Button>
          )}
        </div>
      </div>

      <h3 className="cvb-gs-card-h">
        This role wants <strong>L{card.required_level} {card.display_name}</strong>. Your CV shows <strong>L{card.current_level}</strong>.
      </h3>

      <JdProofBlock excerpts={excerpts} terms={keywords} />

      {phase !== "diff" && (
        <div className="cvb-gs-bullet-wrap">
          <div className="cvb-gs-bullet-label">Current CV line</div>
          <p className="cvb-gs-bullet">{host.bullet_text}</p>
        </div>
      )}

      {phase === "intro" && (
        <div className="cvb-gs-ask">
          <textarea
            id={`anec-${card.skill}`}
            ref={anecRef}
            rows={2}
            className="cvb-rw-input cvb-rw-area"
            value={anecdote}
            aria-label={`Most advanced ${card.display_name} work you did here`}
            onChange={e => { setAnecdote(e.target.value); autoGrow(e.target) }}
            placeholder={`Most advanced ${card.display_name} work you did here (e.g. owned ${card.display_name.toLowerCase()} for a 4-person team)`}
            onKeyDown={e => {
              if (e.key === "Enter" && !e.shiftKey && anecdote.trim()) { e.preventDefault(); void propose(anecdote.trim()) }
            }}
          />
          <div className="cvb-gs-actions">
            {onBack && (
              <Button variant="neutral" size="sm" className="cvb-gs-back-btn" onClick={onBack}>
                <Icon name="chevron-left" size={13} /> Back
              </Button>
            )}
            <div className="cvb-gs-actions-right">
              <Button variant="neutral" size="sm" onClick={onSkip}>Skip</Button>
              <Button size="sm" disabled={!anecdote.trim()} onClick={() => void propose(anecdote.trim())}>
                Surface to L{card.surface_to}
              </Button>
            </div>
          </div>
        </div>
      )}

      <RewriteBody
        phase={phase}
        proposed={proposed}
        onProposedChange={setProposed}
        rationale={rationale}
        version={version}
        reworking={reworking}
        streaming={streaming}
        applying={applying}
        errMsg={errMsg}
        before={host.bullet_text}
        onBack={onBack}
        onAccept={() => void accept(onResolved)}
        onDiscard={reset}
        onRetry={() => void propose(anecdote.trim())}
        onSkip={onSkip}
        onRefine={note => void refine(note)}
      />
    </article>
  )
}

// ── Shared rewrite hook (propose via rewriteBullet, accept via rewriteApply) ──

function useRewrite(
  token: string,
  jobId: string,
  bullet: string,
  keywords: string[],
  host: { section: string; item_index: number; bullet_index: number },
  intent?: "weave",
  initialDraft?: SavedDraft,
  onDraftChange?: (draft: SavedDraft | null) => void,
) {
  const [phase, setPhase] = useState<CardPhase>(initialDraft?.proposed ? "diff" : "intro")
  const [proposed, setProposed] = useState(initialDraft?.proposed ?? "")
  const [rationale, setRationale] = useState<string | null>(initialDraft?.rationale ?? null)
  const [applying, setApplying] = useState(false)
  const [errMsg, setErrMsg] = useState<string | null>(null)
  const [version, setVersion] = useState(initialDraft?.version ?? 0)
  const [reworking, setReworking] = useState(false)

  const stream = useStreamingText()
  const [streaming, setStreaming] = useState(false)
  const modeRef = useRef<"propose" | "refine">("propose")
  const retriedNoFabRef = useRef(false)
  const lastBodyRef = useRef<Record<string, unknown>>({})

  useEffect(() => {
    if (streaming && modeRef.current === "propose" && stream.text) {
      setProposed(stream.text)
      setPhase(p => (p === "proposing" ? "diff" : p))
    }
  }, [streaming, stream.text])

  function startStream(body: Record<string, unknown>, mode: "propose" | "refine") {
    const sent = { ...body, job_id: jobId }
    modeRef.current = mode
    lastBodyRef.current = sent
    setStreaming(true); setErrMsg(null)
    stream.start(cvApi.rewriteBulletStreamPath, token, onStreamDone, sent)
  }

  function onStreamDone(ev: StreamEvent) {
    if (ev.type === "error") {
      setStreaming(false)
      setErrMsg((ev.message as string) ?? "Mentor is unavailable. Try again.")
      setPhase(modeRef.current === "propose" ? "error" : "diff")
      return
    }
    if (ev.mode === "question" && !retriedNoFabRef.current) {
      retriedNoFabRef.current = true
      startStream({ ...lastBodyRef.current, metric: undefined, allow_no_metric: true }, modeRef.current)
      return
    }
    setStreaming(false)
    const nextText = (ev.rewritten_text as string) ?? ""
    const nextRationale = (ev.rationale as string) ?? null
    setProposed(nextText)
    setRationale(nextRationale)
    setVersion(v => {
      const nextVer = modeRef.current === "propose" ? 1 : v + 1
      onDraftChange?.({ proposed: nextText, rationale: nextRationale, version: nextVer })
      return nextVer
    })
    setPhase("diff")
  }

  const propose = useCallback((metric?: string) => {
    retriedNoFabRef.current = false
    setReworking(false); setProposed(""); setPhase("proposing")
    startStream({ bullet, missing_keywords: keywords, metric, allow_no_metric: !!metric, intent }, "propose")
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [token, bullet, keywords, intent])

  const accept = useCallback(async (done: (surfaced: SurfacedLine) => void) => {
    if (!proposed.trim()) return
    setApplying(true); setErrMsg(null)
    try {
      const newText = proposed.trim()
      await cvApi.rewriteApply(token, {
        old_text: bullet, new_text: newText,
        section_hint: host.section, item_index: host.item_index, bullet_index: host.bullet_index,
      })
      setPhase("resolved")
      done({ oldText: bullet, newText })
    } catch {
      setErrMsg("Couldn't save this change. Try again.")
      setApplying(false)
    }
  }, [token, bullet, proposed, host])

  const refine = useCallback((note: string) => {
    const base = proposed.trim()
    if (!base || !note.trim()) return
    retriedNoFabRef.current = false
    setReworking(true)
    startStream({ bullet: base, missing_keywords: keywords, metric: note.trim(), allow_no_metric: true }, "refine")
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [token, proposed, keywords])

  useEffect(() => {
    if (!streaming) setReworking(false)
  }, [streaming])

  const reset = useCallback(() => {
    stream.reset()
    setStreaming(false)
    setPhase("intro"); setProposed(""); setRationale(null)
    setVersion(0); setReworking(false); setErrMsg(null)
    onDraftChange?.(null)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const updateProposed = useCallback((next: string) => {
    setProposed(next)
    onDraftChange?.({ proposed: next, rationale, version: Math.max(1, version) })
  }, [onDraftChange, rationale, version])

  return {
    phase, proposed, setProposed: updateProposed, rationale, version,
    reworking, streaming, applying, propose, refine, accept, reset, errMsg,
  }
}

// ── Shared rewrite UI (working / Grammarly diff / error) ─────────────────────

export function RewriteBody({
  phase, proposed, onProposedChange, rationale, version, reworking, streaming,
  applying, errMsg, before, onBack, onAccept, onDiscard, onRetry, onSkip, onRefine,
}: {
  phase: CardPhase
  proposed: string
  onProposedChange: (v: string) => void
  rationale: string | null
  version: number
  reworking: boolean
  streaming: boolean
  applying: boolean
  errMsg: string | null
  before: string
  onBack?: () => void
  onAccept: () => void
  onDiscard: () => void
  onRetry: () => void
  onSkip: () => void
  onRefine: (note: string) => void
}) {
  const [editing, setEditing] = useState(false)
  const [note, setNote] = useState("")
  const [stepIdx, setStepIdx] = useState(0)
  const [slow, setSlow] = useState(false)

  useEffect(() => {
    if (phase !== "proposing") {
      setStepIdx(0)
      setSlow(false)
      return
    }
    const t1 = setTimeout(() => setStepIdx(1), 900)
    const t2 = setTimeout(() => setStepIdx(2), 2100)
    const tSlow = setTimeout(() => setSlow(true), 3200)
    return () => {
      clearTimeout(t1)
      clearTimeout(t2)
      clearTimeout(tSlow)
    }
  }, [phase])

  function submitRefine() {
    if (!note.trim()) return
    onRefine(note.trim())
    setNote("")
  }

  if (phase === "proposing") {
    return (
      <div className="cvb-gs-working-wrap">
        <div className="cvb-gs-working" role="status" aria-live="polite">
          <MentorThinking size={30} />
          <div className="cvb-gs-working-copy">
            <div className="cvb-gs-working-title">{SURFACE_STEPS[stepIdx]}…</div>
            <div className="cvb-gs-working-sub">
              {slow
                ? "Taking longer than usual — you can skip this card and revisit it anytime."
                : "Keeping every number, company, and outcome intact."}
            </div>
          </div>
        </div>
        <div className="cvb-gs-actions">
          {onBack && (
            <Button variant="neutral" size="sm" className="cvb-gs-back-btn" onClick={onBack}>
              <Icon name="chevron-left" size={13} /> Back
            </Button>
          )}
          <div className="cvb-gs-actions-right">
            <Button variant="neutral" size="sm" onClick={onDiscard}>Cancel</Button>
            <Button variant="outline" size="sm" onClick={onSkip}>Skip for now</Button>
          </div>
        </div>
      </div>
    )
  }

  if (phase === "resolved") {
    return (
      <div className="cvb-gs-resolved" role="status">
        <Icon name="check" size={14} stroke={3} /> Surfaced
      </div>
    )
  }

  if (phase === "error") {
    return (
      <div className="cvb-gs-error-card" role="alert">
        <div className="cvb-gs-error-copy">
          <span className="cvb-gs-error-msg">{errMsg}</span>
          <span className="cvb-gs-error-sub">Your original CV line is untouched.</span>
        </div>
        <div className="cvb-gs-error-actions">
          {onBack && (
            <Button variant="neutral" size="sm" className="cvb-gs-back-btn" onClick={onBack}>
              <Icon name="chevron-left" size={13} /> Back
            </Button>
          )}
          <div className="cvb-gs-actions-right">
            <Button variant="neutral" size="sm" onClick={onSkip}>Skip</Button>
            <Button size="sm" onClick={onRetry}>Try again</Button>
          </div>
        </div>
      </div>
    )
  }

  if (phase === "diff") {
    const unchanged = !streaming && !reworking && Boolean(proposed.trim()) && !hasVisibleChange(before, proposed)
    const isEditing = !streaming && !reworking && editing
    return (
      <div className={`cvb-rw-diff${reworking ? " reworking" : ""}`} aria-busy={reworking || streaming}>
        <div className="cvb-diff-card">
          <div className="cvb-diff-head">
            <span className="cvb-rw-diff-tag">
              {streaming ? "Drafting…" : `Mentor's edit${version > 1 ? ` · v${version}` : ""}`}
            </span>

            {reworking ? (
              <span className="cvb-rw-reworking" role="status">
                <Icon name="history" size={11} /> Reworking…
              </span>
            ) : !streaming ? (
              <Button
                variant={isEditing ? "solid" : "neutral"}
                size="sm"
                aria-pressed={isEditing}
                onClick={() => setEditing(e => !e)}
              >
                <Icon name={isEditing ? "check" : "edit"} size={12} /> {isEditing ? "Done" : "Edit"}
              </Button>
            ) : null}
          </div>

          {isEditing ? (
            <textarea
              className="cvb-rw-input cvb-rw-diff-edit"
              value={proposed}
              onChange={e => onProposedChange(e.target.value)}
              rows={3}
              autoFocus
            />
          ) : (
            <div className="cvb-rw-diff-new">
              <InlineWordDiff before={before} after={proposed} streaming={streaming} />
            </div>
          )}

          {unchanged ? (
            <div className="cvb-diff-warn" role="status">
              No wording change yet — tell Mentor what to emphasize below, or edit directly.
            </div>
          ) : rationale ? (
            <div className="cvb-rw-rationale">{rationale}</div>
          ) : null}
        </div>

        <div className="cvb-rw-refine">
          <div className="cvb-rw-refine-row">
            <input
              id="rw-refine"
              className="cvb-rw-input"
              value={note}
              aria-label="Tell Mentor what to tweak"
              onChange={e => setNote(e.target.value)}
              placeholder="Tell Mentor what to tweak (e.g. deal size, scope, seniority)"
              disabled={applying || streaming}
              onKeyDown={e => { if (e.key === "Enter" && !reworking) { e.preventDefault(); submitRefine() } }}
            />
            <Button
              variant="outline"
              size="sm"
              loading={reworking}
              disabled={applying || streaming || !note.trim()}
              onClick={submitRefine}
            >
              <Icon name="edit" size={12} /> {reworking ? "Refining…" : "Refine"}
            </Button>
          </div>
          {errMsg && <div className="cvb-rw-refine-err" role="alert">{errMsg}</div>}
        </div>

        <div className="cvb-gs-actions">
          {onBack && (
            <Button variant="neutral" size="sm" className="cvb-gs-back-btn" onClick={onBack}>
              <Icon name="chevron-left" size={13} /> Back
            </Button>
          )}
          <div className="cvb-gs-actions-right">
            <Button variant="neutral" size="sm" onClick={onSkip} disabled={applying}>Skip</Button>
            <Button
              size="sm"
              loading={applying}
              disabled={streaming || reworking || !proposed.trim()}
              onClick={onAccept}
            >
              <Icon name="check" size={13} stroke={2.5} /> {applying ? "Saving…" : "Accept & next"}
            </Button>
          </div>
        </div>
      </div>
    )
  }
  return null
}

// ── Batch checkpoint: keep going through more gaps, or wrap up here ───────────

function Checkpoint({ resolved, remaining, onContinue, onWrap }: {
  resolved: number; remaining: number; onContinue: () => void; onWrap: () => void
}) {
  return (
    <div className="cvb-gs-checkpoint">
      <div className="cvb-gs-checkpoint-h">
        <Icon name="check" size={14} stroke={3} />
        {resolved > 0
          ? `Surfaced ${resolved} skill${resolved === 1 ? "" : "s"} so far.`
          : "Paused here."}
      </div>
      <p className="cvb-gs-checkpoint-lede">
        {remaining} more {remaining === 1 ? "gap is" : "gaps are"} ready when you are.
        Keep going, or wrap up and review what you&apos;ve surfaced.
      </p>
      <div className="cvb-gs-actions">
        <div className="cvb-gs-actions-right">
          <Button variant="neutral" size="sm" onClick={onWrap}>Wrap up</Button>
          <Button size="sm" onClick={onContinue}>
            <Icon name="arrow-right" size={12} /> Keep going · {Math.min(SESSION_BATCH, remaining)} more
          </Button>
        </div>
      </div>
    </div>
  )
}

// ── Flywheel upgrade: claim a practice-proven level onto its host bullet ──────

function UpgradeRow({ token, jobId, upgrade, onApplied }: {
  token: string; jobId: string; upgrade: UpgradeOffer; onApplied: (surfaced?: SurfacedLine) => void
}) {
  const host = upgrade.host
  const meta = (
    <>L{upgrade.from_level} → <strong>L{upgrade.to_level}</strong> proven</>
  )

  if (!host) {
    if (upgrade.ladder_max_level === 0) {
      return (
        <div className="cvb-gs-row proven">
          <span className="cvb-gs-row-name">{upgrade.display_name}</span>
          <span className="cvb-gs-row-meta">{meta}</span>
        </div>
      )
    }
    return (
      <Link href={prepHref({ jobId, skill: upgrade.skill })} target="_blank" rel="noopener noreferrer" className="cvb-gs-row is-interactive proven">
        <span className="cvb-gs-row-name">{upgrade.display_name}</span>
        <span className="cvb-gs-row-meta">{meta}</span>
      </Link>
    )
  }

  return (
    <ClaimableUpgrade token={token} jobId={jobId} upgrade={upgrade} host={host} meta={meta} onApplied={onApplied} />
  )
}

function ClaimableUpgrade({ token, jobId, upgrade, host, meta, onApplied }: {
  token: string
  jobId: string
  upgrade: UpgradeOffer
  host: NonNullable<UpgradeOffer["host"]>
  meta: React.ReactNode
  onApplied: (surfaced?: SurfacedLine) => void
}) {
  const { phase, proposed, setProposed, rationale, version, reworking, streaming, applying, propose, refine, accept, reset, errMsg } =
    useRewrite(token, jobId, host.bullet_text, [upgrade.display_name], host)

  if (phase === "intro") {
    return (
      <div className="cvb-gs-row proven">
        <span className="cvb-gs-row-name">{upgrade.display_name}</span>
        <span className="cvb-gs-row-meta">{meta}</span>
        <Button size="sm" className="cvb-gs-claim" onClick={() => void propose()}>
          <Icon name="check" size={12} stroke={3} /> Claim on CV
        </Button>
      </div>
    )
  }

  return (
    <div className="cvb-gs-row proven claiming">
      <div className="cvb-gs-claim-head">
        <span className="cvb-gs-row-name">{upgrade.display_name}</span>
        <span className="cvb-gs-row-meta">{meta}</span>
      </div>
      <RewriteBody
        phase={phase} proposed={proposed} onProposedChange={setProposed} rationale={rationale}
        version={version} reworking={reworking} streaming={streaming} applying={applying} errMsg={errMsg} before={host.bullet_text}
        onAccept={() => void accept(onApplied)} onDiscard={reset} onRetry={() => void propose()} onSkip={reset}
        onRefine={note => void refine(note)}
      />
    </div>
  )
}

// ── Closing panel: honest summary + Preparation Room handoff ──────────────────

function ClosingPanel({
  token, jobId, resolved, totalDeck, skippedIndices, startProved, proof,
  practiceSkills, upgrades, unmatched, onRevisitSkipped, onApplied, onClose,
}: {
  token: string
  jobId: string
  resolved: number
  totalDeck: number
  skippedIndices: number[]
  startProved: number | null
  proof: AsksProved | null
  practiceSkills: { skill: string; display_name: string; is_primary: boolean; reason: "absent" | "shallow"; ladder: number }[]
  upgrades: GapPlanResponse["upgrade_offers"]
  unmatched: boolean
  onRevisitSkipped?: () => void
  onApplied: (surfaced?: SurfacedLine) => void
  onClose: () => void
}) {
  const drillable = practiceSkills.filter(s => s.ladder > 0)
  const trackedOnly = practiceSkills.filter(s => s.ladder === 0)
  const skippedCount = skippedIndices.length

  return (
    <div className="cvb-gs-closing">
      {resolved > 0 && proof && startProved != null && proof.proved > startProved && (
        <div className="cvb-gs-climb" role="status">
          <span className="cvb-gs-climb-from">{startProved}</span>
          <span className="cvb-gs-climb-arrow" aria-hidden>→</span>
          <span className="cvb-gs-climb-to tabnum">{proof.proved}<span>/{proof.total}</span></span>
          <span className="cvb-gs-climb-cap">asks proved, this session</span>
        </div>
      )}

      {resolved > 0 && (
        <div className="cvb-gs-summary-bar">
          <div className="cvb-gs-tally" role="status">
            <Icon name="check" size={14} stroke={3} />
            {totalDeck > 0 && skippedCount > 0
              ? `Surfaced ${resolved} of ${totalDeck} skills on your CV`
              : `Surfaced ${resolved} skill${resolved === 1 ? "" : "s"} on your CV`}
          </div>
          {onRevisitSkipped && skippedCount > 0 && (
            <Button variant="outline" size="sm" onClick={onRevisitSkipped}>
              Revisit {skippedCount} skipped {skippedCount === 1 ? "skill" : "skills"}
            </Button>
          )}
        </div>
      )}

      {resolved === 0 && onRevisitSkipped && skippedCount > 0 && (
        <div className="cvb-gs-summary-bar">
          <div className="cvb-gs-tally open" role="status">
            Skipped {skippedCount} {skippedCount === 1 ? "skill" : "skills"} — nothing changed yet.
          </div>
          <Button variant="outline" size="sm" onClick={onRevisitSkipped}>
            Revisit skipped
          </Button>
        </div>
      )}

      {upgrades.length > 0 && (
        <section className="cvb-gs-section">
          <div className="cvb-gs-section-h proven">You&apos;ve already proven these</div>
          {upgrades.map(u => (
            <UpgradeRow key={u.skill} token={token} jobId={jobId} upgrade={u} onApplied={onApplied} />
          ))}
        </section>
      )}

      {practiceSkills.length > 0 && (
        <section className="cvb-gs-section cvb-gs-prep-card">
          <div className="cvb-gs-prep-head">
            <div className="cvb-gs-section-h build">Saved to your Preparation Room</div>
            <p className="cvb-gs-prep-lede">
              These skills aren&apos;t on your CV yet — Myro saved this role to Preparation so you can practice and build them without fabricating.
            </p>
          </div>

          {drillable.length > 0 && (
            <div className="cvb-gs-drill-list">
              {drillable.map(skill => (
                <div key={skill.skill} className="cvb-gs-row is-interactive build">
                  <span className="cvb-gs-row-name">{skill.display_name}</span>
                  <span className="cvb-gs-row-meta">
                    {skill.is_primary && skill.reason === "absent" && (
                      <span className="cvb-gs-primary-tag">Primary</span>
                    )}
                    <Button
                      variant="outline"
                      size="sm"
                      render={<Link href={prepHref({ jobId, skill: skill.skill })} target="_blank" rel="noopener noreferrer" />}
                    >
                      Practice ↗
                    </Button>
                  </span>
                </div>
              ))}
            </div>
          )}

          {trackedOnly.length > 0 && (
            <div className="cvb-gs-skill-pills" aria-label="Skills tracked in Preparation Room">
              {trackedOnly.map(skill => (
                <span key={skill.skill} className="cvb-gs-skill-pill">
                  {skill.display_name}
                  {skill.is_primary && skill.reason === "absent" && (
                    <span className="cvb-gs-primary-dot" title="Primary requirement" aria-label="Primary requirement" />
                  )}
                </span>
              ))}
            </div>
          )}
        </section>
      )}

      {resolved === 0 && upgrades.length === 0 && practiceSkills.length === 0 && skippedCount === 0 && (
        unmatched ? (
          <div className="cvb-gs-tally open" role="status">Nothing on your CV says this yet.</div>
        ) : (
          <div className="cvb-gs-tally"><Icon name="check" size={14} stroke={3} /> No gaps to close — your CV already speaks this role.</div>
        )
      )}

      <div className="cvb-gs-foot">
        {(practiceSkills.length > 0 || resolved > 0) && (
          <Button
            variant="outline"
            size="sm"
            render={<Link href={prepHref({ jobId, step: 2 })} />}
          >
            Open Preparation Room →
          </Button>
        )}
        <Button size="sm" onClick={onClose}>
          {resolved > 0 ? "Done · Review CV" : "Done"}
        </Button>
      </div>
    </div>
  )
}

function Backdrop({ children, onClose }: { children: React.ReactNode; onClose: () => void }) {
  const node = (
    <div className="cvb-modal-backdrop" role="dialog" aria-modal="true" aria-label="Tailor with Mentor" onClick={onClose}>
      {children}
    </div>
  )
  return typeof document !== "undefined" ? createPortal(node, document.body) : node
}
