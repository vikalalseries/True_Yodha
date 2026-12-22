"use client"

/**
 * Onboarding's Direction step — five screens, one write.
 *
 * It used to ask everything at once: a list of role families, a level, a set of
 * cities, lean/avoid and a Myro name, stacked down one page with the submit
 * button under all of it. Same defect as Myro Search, and the same fix, so it
 * uses the same chrome rather than a second copy of it.
 *
 * What did NOT change: the state, the derivations, and `submit()`. Every answer
 * still reaches `onboarding.saveTarget` in ONE call at the end — including the
 * Career Band, which is why a person who abandons at step three has changed
 * nothing about their account.
 *
 * The step is score-free on purpose: the cohort selected here is what CREATES
 * the score.
 */

import { useEffect, useMemo, useRef, useState } from "react"
import { useRouter } from "next/navigation"
import { useQueries, useQuery, useQueryClient } from "@tanstack/react-query"

import { WeaveLoom } from "@/components/cv/builder/mentor-thinking"
import { StepActions, StepBack, StepRibbon } from "@/components/journey/journey-chrome"
import { DirectionReadCard } from "@/components/onboarding/direction-read-card"
import { StickyOnboardingActionBar } from "@/components/onboarding/sticky-action-bar"
import {
  BandStep, DirectionStep, LevelStep, RoleStep, WhereStep,
} from "@/components/onboarding/target-steps"
import {
  DIRECTION_STEP_KEYS,
  type DirectionStepKey,
  initialDirectionStepIndex,
  MAX_TARGET_ROLES,
} from "@/lib/career-target"
export { initialDirectionStepIndex } from "@/lib/career-target"
import { invalidateTargetRoleData } from "@/lib/domain-data"
import { useCareerBandOptions } from "@/lib/hooks/use-career-bands"
import {
  emitJourneyPhase, onboarding, users as usersApi,
  type CareerBand, type OnboardingResult, type RoleFamily, type TargetSeniority,
} from "@/lib/api"
import { useDebouncedValue } from "@/lib/hooks/use-debounced-value"
import { trackEvent } from "@/lib/analytics"

type AwaitingTarget = Extract<OnboardingResult, { kind: "awaiting_target" }>
type Props = {
  token: string
  result: AwaitingTarget
  onConfirmed: () => void
  /** Review the previous step. Non-destructive — nothing here is cleared. */
  onBack?: () => void
  /** Return to where the user actually is, leaving this answer untouched. */
  onForward?: () => void
}

const NAME_RE = /^[a-z0-9-]{3,32}$/

/** Whether Myro may PROPOSE this family, or must only offer it.
 *
 *  The old gate was `matched_skill_count >= 3` — three of the user's skills
 *  appearing anywhere in the family. That number is a function of family SIZE
 *  (a 2,326-job cluster holds 2,322 distinct skills), which is the exact bug
 *  migration 20260909100000 removed from the ranking. It fired for 150 of the
 *  156 users whose rank-1 was Business Operations and 109 of 116 whose rank-1
 *  was AI/ML: 7 users in 10 had a direction pre-ticked their CV never implied.
 *
 *  Two conditions now, both readable on the screen itself:
 *    - not a residual bucket. Myro cannot defend "Business Operations" as
 *      somebody's direction, so it offers one and never asserts one.
 *    - the person holds a skill the cluster is actually known for.
 *
 *  Measured over 379 users' rank-1 family: 91.8% hold one of its top skills,
 *  23.7% rank a catch-all first, and the pair fires for 72.6% against the old
 *  gate's 80.5%. Below it the screen stays blank and asks — the same "never
 *  guesses" rule seniority already follows. */
function mayPropose(role: RoleFamily): boolean {
  if (role.is_catch_all) return false
  const wanted = new Set(role.top_skills ?? [])
  return (role.matched_skills ?? []).some((skill) => wanted.has(skill))
}

/** A catch-all may be on the list. It may not sit first when a real family is there. */
function withRealPrimary(picks: RoleFamily[]): RoleFamily[] {
  const index = picks.findIndex((pick) => !pick.is_catch_all)
  if (index <= 0) return picks
  return [picks[index], ...picks.slice(0, index), ...picks.slice(index + 1)]
}

const STEP_KEYS = DIRECTION_STEP_KEYS
type StepKey = DirectionStepKey
const STEP_TITLE: Record<StepKey, string> = {
  band: "Field", work: "The work", level: "Level", where: "Where", about: "About you",
}

export function TargetConfirm({ token, result, onConfirmed, onBack, onForward }: Props) {
  const router = useRouter()
  const queryClient = useQueryClient()
  const [selected, setSelected] = useState<RoleFamily[]>(
    () => withRealPrimary(result.selected?.families ?? []),
  )
  const [roleSearch, setRoleSearch] = useState("")
  const [showSearch, setShowSearch] = useState(false)
  const [locations, setLocations] = useState<string[]>(result.selected?.locations ?? [])
  const [lean, setLean] = useState<string[]>(result.direction?.lean ?? [])
  const [avoid, setAvoid] = useState<string[]>(result.direction?.avoid ?? [])
  /** Their stored answer, or nothing yet — the pre-tick happens in an effect
   *  below, because the options may not be in this payload at all. */
  const [bands, setBands] = useState<CareerBand[]>(result.selected?.career_bands ?? [])

  // `confirm-skills` hands this screen `include_families=False`, so an empty
  // `result.families` is the loading path, not an empty market. Tagging that
  // as `no_families` made every Direction start look like a dead picker.
  useEffect(() => {
    emitJourneyPhase(token, "direction", "started")
  }, [token])
  const [seniority, setSeniority] = useState<TargetSeniority | null>(
    result.selected?.seniority ?? result.seniority.value,
  )
  /**
   * Years in the craft. Seeded from the stored number when there is one — a
   * correction she already made, or the reading the `cv_years` forward pass took
   * off her banked CV — and otherwise from what this CV parse read.
   *
   * `null` stays `null`. It means "we could not read it", and defaulting to 0
   * would make every "2+ years" listing ineligible: a worse answer than none.
   */
  const [years, setYears] = useState<number | null>(
    result.selected?.years_experience ?? result.seniority.years ?? null,
  )
  /** The number's provenance as it ARRIVED. Once she edits the field it is hers,
   *  so the step stops crediting the CV for it. */
  const [yearsSource, setYearsSource] = useState<"user" | "cv" | null>(
    result.selected?.years_experience_source
      ?? (result.seniority.source === "experience_years" ? "cv" : null),
  )
  const [ninja, setNinja] = useState(() => (result.ninja?.ninja_name ?? "").toLowerCase())
  const [ninjaClaimed, setNinjaClaimed] = useState(() => Boolean(result.ninja?.claimed))
  const [busy, setBusy] = useState(false)
  const [saveLine, setSaveLine] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  /**
   * Myro's read: the whole direction, proposed from the CV, confirmed in one tap.
   *
   * Only for someone with no direction yet. A person reviewing theirs has
   * answers, and the wizard is how they change one. `null` from the server, or
   * a failed read, opens the wizard exactly as before.
   */
  const firstDirection = (result.selected?.families ?? []).length === 0 && !onForward
  const readQuery = useQuery({
    queryKey: ["direction-read", result.baseline_version_id],
    queryFn: () => onboarding.directionRead(token),
    enabled: firstDirection,
    staleTime: Infinity,
    retry: false,
  })
  const read = readQuery.data ?? null
  const [mode, setMode] = useState<"read" | "wizard">(firstDirection ? "read" : "wizard")
  const showRead = mode === "read" && firstDirection && !readQuery.isError
    && (readQuery.isLoading || read !== null)

  /**
   * The band options, from the payload or fetched.
   *
   * ⚠️ They are NOT always in the payload. `confirm-skills` builds its
   * `awaiting_target` with `include_families=False` so the button is not blocked
   * on those reads, and that response is handed straight to this component by
   * `first-run-skill-review` — which is the path EVERY user finishing onboarding
   * takes. Families already had this fallback; bands shipped without one, so
   * step one rendered four empty slots for exactly the people the step exists
   * for. Caught only by logging in as the QA account and looking.
   */
  const bandQuery = useCareerBandOptions(token, (result.bands ?? []).length === 0)
  // Memoised because the proposal effect below depends on it — a fresh array
  // every render would re-run that effect on every render.
  const bandOptions = useMemo(
    () => ((result.bands ?? []).length > 0 ? result.bands : (bandQuery.data ?? [])),
    [result.bands, bandQuery.data],
  )

  /**
   * Open on an answer — the same rule the role list and the level step follow.
   *
   * Proposed at most once and never re-proposed: a user who unticks a band has
   * answered, and the screen must not argue. It cannot live in `useState` any
   * more because the options can arrive a request later than the component.
   */
  const bandProposedRef = useRef(false)
  useEffect(() => {
    if (bandProposedRef.current) return
    if ((result.selected?.career_bands ?? []).length > 0 || bands.length > 0) {
      bandProposedRef.current = true
      return
    }
    const top = bandOptions[0]          // fit-ordered by the server
    if (!top) return                    // still loading — not "no answer"
    bandProposedRef.current = true
    setBands([top.band])
  }, [bandOptions, bands.length, result.selected?.career_bands])

  // Suggestions follow the bands the user just picked. The payload's families
  // were resolved against their STORED bands, so a band changed on screen has to
  // re-ask — keyed on the bands, which is also what stops it re-fetching while
  // they page back and forth without changing anything.
  const bandKey = [...bands].sort().join(",")
  const bandsChanged = bandKey !== [...(result.selected?.career_bands ?? [])].sort().join(",")
  const bootFamilies = useQuery({
    queryKey: ["role-families", "suggested", bandKey],
    queryFn: () => onboarding.roleFamilies(token, undefined, bands),
    enabled: result.families.length === 0 || bandsChanged,
  })
  // Same settled-term rule as RoleFamilyPicker: one request per term the user
  // stopped on, not one per keystroke.
  const roleTerm = useDebouncedValue(roleSearch, 200).trim()
  // NO bands here, deliberately. Seven of the fourteen most recent people to
  // finish Direction chose a family nobody had suggested to them — they got
  // there through this box. Scoping it to the bands they had just picked would
  // shut the door that rescued half of them.
  const searchedFamilies = useQuery({
    queryKey: ["role-families", roleTerm],
    queryFn: () => onboarding.roleFamilies(token, roleTerm),
    enabled: showSearch && roleTerm.length >= 2,
    staleTime: 60_000,
  })
  const locationQueries = useQueries({
    queries: selected.map((family) => ({
      queryKey: ["role-family-locations", family.family],
      queryFn: () => onboarding.roleFamilyLocations(token, family.family),
    })),
  })
  // Not memoised. `useQueries` hands back a fresh array every render, so any
  // dep array over it either recomputes anyway or has to be hand-rolled from
  // `dataUpdatedAt` — cleverness that goes stale the first time the shape
  // changes. This is a fold over at most three small arrays.
  const locationOptions = (() => {
    const byName = new Map<string, number>()
    for (const query of locationQueries) {
      for (const option of query.data ?? []) {
        byName.set(option.location, (byName.get(option.location) ?? 0) + option.open_count)
      }
    }
    return Array.from(byName.entries())
      .sort((a, b) => b[1] - a[1])
      .map(([location, open_count]) => ({ location, open_count }))
  })()

  const searching = showSearch && roleSearch.trim().length >= 2
  // Memoised because the proposal effect below depends on it: a fresh array
  // every render would re-run the effect on every render.
  const suggested = useMemo(
    () => (bootFamilies.data ?? (result.families.length > 0 ? result.families : [])),
    [result.families, bootFamilies.data],
  )

  /**
   * Open on an answer, not a blank.
   *
   * Seniority has worked this way from the start — `seniority_from_cv` is "the
   * pre-filled answer", and its docstring carries the rule this follows:
   * "Never guesses. Unknown stays unknown so the direction step asks instead of
   * inventing a band the CV does not support."
   *
   * Roles were the asymmetry: the list handed to this screen is ALREADY ranked
   * by overlap with the user's own CV skills (`list_role_families` takes their
   * skill ids), and we showed it as a blank menu anyway. 233 users reached this
   * screen, chose nothing, and left — and a target roughly triples apply rate,
   * 26% against 9%.
   *
   * So: propose the top-ranked family, and only when the evidence carries it.
   * Measured over 60 real users' top family — 88% match on 3+ skills, 12% on
   * one or two, none on zero. Below the floor this stays blank and asks, which
   * is the seniority rule applied to the other half of the same screen.
   *
   * Proposed at most once, and never re-proposed: a user who removes it has
   * answered, and the screen must not argue.
   */
  const proposedRef = useRef(false)
  const submitLock = useRef(false)
  useEffect(() => {
    if (proposedRef.current) return
    if (selected.length > 0) { proposedRef.current = true; return }
    const top = suggested[0]
    if (!top) return                       // list still loading — not "no answer"
    proposedRef.current = true
    if (mayPropose(top)) setSelected([top])
  }, [suggested, selected.length])
  const listed = searching ? (searchedFamilies.data ?? []) : suggested
  // A pick changes colour where it stands. Hoisting `selected` above `listed`
  // made every click jump to the top. A family that is not in this list (a
  // search hit after the box is cleared) still has to be visible, so it follows
  // the list instead of leading it.
  const inList = new Set(listed.map((row) => row.family))
  const families = [...listed, ...selected.filter((row) => !inList.has(row.family))]
  const totalOpen = selected.reduce((sum, family) => sum + family.open_count, 0)
  const ninjaOk = ninjaClaimed || NAME_RE.test(ninja.trim())
  const canSubmit = selected.length > 0 && Boolean(seniority) && ninjaOk && !busy

  /**
   * What each step still needs — the same rule Myro Search lands on.
   *
   * A returning user reviewing their direction (`onForward` is present, so
   * they came back deliberately) has answers already; walking them through
   * four screens to change one is the toll a stepped flow must not charge.
   */
  const needs: Record<StepKey, boolean> = {
    // What is on screen, like `work` and `level`. It read the SAVED bands, so the
    // dot stayed on the Field step for the whole flow after a person accepted the
    // pre-tick. The opening step is still the Field step on a first visit: this
    // is evaluated before the pre-tick lands, while `bands` is empty.
    band: bands.length === 0,
    work: selected.length === 0,
    level: !seniority,
    where: false, // Leaving it open searches everywhere. That is an answer.
    about: !ninjaOk,
  }
  const [at, setAt] = useState<number>(() => initialDirectionStepIndex(needs))
  const step = STEP_KEYS[at]
  const isLast = at === STEP_KEYS.length - 1
  const goTo = (next: number) => setAt(Math.min(Math.max(next, 0), STEP_KEYS.length - 1))

  function toggleFamily(family: RoleFamily) {
    setError(null)
    setSelected((current) => {
      const without = current.filter((pick) => pick.family !== family.family)
      if (without.length !== current.length) return withRealPrimary(without)
      if (current.length >= MAX_TARGET_ROLES) return current
      // A direction found outside your fields means the fields were wrong, not
      // that the pick is. Myro widens rather than refusing — which is also why
      // the search box is never band-scoped.
      const gained = (family.bands ?? []).filter((band) => !bands.includes(band))
      if (gained.length > 0) setBands([...bands, ...gained])
      return withRealPrimary([...current, family])
    })
    setLocations([])
  }

  /**
   * Direction's terminal outcomes.
   *
   * `started` alone was half a signal. Every other phase in
   * `cv_upload_phase_events` carries at least one terminal outcome; this one
   * had 45 `started` rows and nothing else, so a save that threw and a person
   * who walked away were the same row. 5 of the 26 people who have reached this
   * step left without a target and the table could not say which kind of leaving
   * it was.
   *
   * Emitted from `submit()` only — the one place the step can end on purpose.
   */
  async function submit(picked?: { families: RoleFamily[]; bands: CareerBand[]; locations: string[] }) {
    // `picked` is Myro's read, confirmed as a whole; the wizard submits its state.
    const pickedFamilies = picked?.families ?? selected
    const chosenBands = picked?.bands ?? bands
    const chosenLocations = picked?.locations ?? locations
    if (submitLock.current || busy || !seniority || pickedFamilies.length === 0 || !ninjaOk) return
    submitLock.current = true
    setBusy(true); setError(null)
    // The target either reached the database or it did not, and four things
    // inside this `try` run AFTER it lands — the cache invalidation, the
    // analytics event, the handoff, the navigation. A throw from any of them
    // would otherwise be caught and recorded as a failed save, giving one
    // attempt both a `succeeded` and a `failed` row. Two rows that contradict
    // each other are worse than the none this step had.
    let saved = false
    try {
      if (!ninjaClaimed) {
        const chosen = ninja.trim().toLowerCase()
        if (!NAME_RE.test(chosen)) {
          // A real dead end, not a throw: the button was enabled (`ninjaOk` read
          // the same regex), the name failed it, and nothing is saved. Without
          // this it is indistinguishable from never pressing the button.
          emitJourneyPhase(token, "direction", "failed", { reasonCode: "ninja_name_invalid" })
          setError("Myro name: 3–32 characters, lowercase letters, numbers, dashes.")
          setBusy(false)
          setSaveLine(null)
          submitLock.current = false
          return
        }
        setSaveLine("Claiming your Myro name.")
        const res = await usersApi.updateNinjaName(token, chosen)
        trackEvent("ninja_name_claimed", {
          choice: res.ninja_name === (result.ninja?.ninja_name ?? "").toLowerCase() ? "kept" : "edited",
          surface: "direction",
        })
        setNinjaClaimed(true)
        setNinja(res.ninja_name)
      }
      setSaveLine("Saving your direction.")
      await onboarding.saveTarget(token, {
        // The FAMILY, not `label`. What the person chose is the cluster, and
        // `target_role_titles` is what Settings chips, Practice and the score
        // header all render — storing the modal job title there showed them
        // "Custom Software Engineer" for a direction they picked as
        // "Software Development", and named twenty families identically.
        role_titles: pickedFamilies.map((family) => family.family),
        role_families: pickedFamilies.map((family) => family.family),
        career_bands: chosenBands,
        seniority,
        // Omitted when unknown, because the write path treats a supplied number
        // as HER answer and marks it `user` forever. Sending null to mean "still
        // unknown" would record an unanswered field as a decision.
        ...(years != null ? { years_experience: years } : {}),
        locations: chosenLocations,
        lean,
        avoid,
        finish_onboarding: true,
      })
      // After the write, before the navigation — the same order `confirm`
      // uses. The target is in the database by this line; everything below is
      // the app catching up with that fact.
      saved = true
      emitJourneyPhase(token, "direction", "succeeded")
      trackEvent("onboarding_direction_confirmed", {
        via: picked ? "read" : "wizard",
        band_count: chosenBands.length,
        // 1 when they kept Myro's reading untouched, 0 when they corrected it —
        // the 62.4% this step exists because of, measured on our own users.
        band_kept: chosenBands.length === 1 && chosenBands[0] === bandOptions[0]?.band ? 1 : 0,
        role_count: pickedFamilies.length,
        location_count: chosenLocations.length,
        lean_count: lean.length,
        avoid_count: avoid.length,
      })
      await invalidateTargetRoleData(queryClient)
      onConfirmed()
      router.replace("/market")
    } catch (reason) {
      setBusy(false)
      setSaveLine(null)
      submitLock.current = false
      const detail = reason instanceof Error ? reason.message : "Could not save your direction."
      // Only when nothing was written. Covers the two writes that can fail
      // before the target lands: claiming the Myro name, and saving the target
      // itself. Which one threw is in `errorDetail`.
      if (!saved) emitJourneyPhase(token, "direction", "failed", { errorDetail: detail })
      setError(detail)
    }
  }

  /** Only where there is genuinely something to skip. Under a step the user has
   *  already answered, "Skip for now" offers to skip nothing. */
  const skippable = step === "where" && locations.length === 0

  /** The read's answers as the wizard's own state, so "Change" opens on them. */
  const readBands = (): CareerBand[] =>
    Array.from(new Set((read?.families ?? []).flatMap((family) => family.bands ?? [])))

  if (showRead) {
    return (
      <section className="mx-auto w-full max-w-lg pb-40" aria-labelledby="target-title">
        <div className="mb-5 flex items-center gap-2">
          {onBack ? <StepBack onBack={onBack} label="Back to your CV" /> : null}
          <span id="target-title" className="font-mono text-[length:var(--tm-fs-micro)] uppercase tracking-[0.14em] text-[var(--tm-text-muted)]">
            Direction
          </span>
        </div>
        {read ? (
          <DirectionReadCard
            read={read}
            seniority={seniority}
            onSeniority={(value) => { setSeniority(value); setError(null) }}
            publicName={ninjaClaimed ? null : ninja.trim() || null}
          />
        ) : (
          <WeaveLoom align="inline" lines={["Reading your CV"]} settled={false} />
        )}
        <StickyOnboardingActionBar
          contentClassName="box-content max-w-lg px-[var(--tm-page-px)] pt-3"
          above={saveLine ? (
            <div className="mx-auto box-content max-w-lg px-[var(--tm-page-px)] pb-1 pt-3">
              <WeaveLoom align="inline" lines={[saveLine]} settled={false} />
            </div>
          ) : null}
        >
          <StepActions
            primaryLabel="Looks right"
            primaryDisabled={!read || !seniority || !ninjaOk || busy}
            note={
              error ? <span role="alert" className="text-[var(--tm-danger)]">{error}</span>
              : read && !seniority ? "Pick your level."
              : null
            }
            onPrimary={() => {
              if (!read) return
              void submit({ families: read.families, bands: readBands(), locations: read.locations })
            }}
            secondaryLabel={read && !busy ? "Change" : null}
            onSecondary={() => {
              if (!read) return
              setSelected(withRealPrimary(read.families))
              setBands(readBands())
              setLocations(read.locations)
              setMode("wizard")
              goTo(STEP_KEYS.indexOf("work"))
            }}
          />
        </StickyOnboardingActionBar>
      </section>
    )
  }

  return (
    // Centred here, not by the host: this component owns a centred sticky bar,
    // so it owns the axis too. On /market the host was a plain padded div, the
    // column sat on the left gutter and Continue on the viewport's centre line.
    <section className="mx-auto w-full max-w-lg pb-40" aria-labelledby="target-title">
      <div className="mb-5 flex flex-col gap-3">
        <div className="flex items-center gap-2">
          {at > 0 ? (
            <StepBack onBack={() => goTo(at - 1)} />
          ) : onBack ? (
            <StepBack onBack={onBack} label="Back to your CV" />
          ) : null}
          <span id="target-title" className="font-mono text-[length:var(--tm-fs-micro)] uppercase tracking-[0.14em] text-[var(--tm-text-muted)]">
            Direction
          </span>
        </div>
        <StepRibbon
          steps={STEP_KEYS.map((key) => ({
            key,
            title: STEP_TITLE[key],
            asks: needs[key],
            askLabel: needs[key] ? "needs an answer" : undefined,
          }))}
          current={step}
          onJump={(key) => goTo(STEP_KEYS.indexOf(key as StepKey))}
          label="Direction steps"
        />
      </div>

      {step === "band" ? (
        <BandStep options={bandOptions} selected={bands} onChange={setBands} />
      ) : null}

      {step === "work" ? (
        <RoleStep
          families={families}
          selected={selected}
          roleSearch={roleSearch}
          empty={!showSearch && suggested.length === 0 && !bootFamilies.isLoading}
          onToggle={toggleFamily}
          onShowSearch={setShowSearch}
          onSearch={setRoleSearch}
        />
      ) : null}

      {step === "level" ? (
        <LevelStep
          evidence={result.seniority}
          value={seniority}
          years={years}
          yearsSource={yearsSource}
          onChange={setSeniority}
          onYearsChange={(next) => {
            setYears(next)
            setYearsSource("user")
          }}
        />
      ) : null}

      {step === "where" ? (
        <WhereStep
          totalOpen={totalOpen}
          options={locationOptions}
          selected={locations}
          onChange={setLocations}
        />
      ) : null}

      {step === "about" ? (
        <DirectionStep
          lean={lean}
          avoid={avoid}
          proposed={result.direction?.proposed ?? []}
          onDirection={(next) => { setLean(next.lean); setAvoid(next.avoid) }}
          ninja={ninja}
          ninjaClaimed={ninjaClaimed}
          onNinja={(value) => { setNinja(value); setError(null) }}
        />
      ) : null}

      {/* `box-content` puts the gutter OUTSIDE the 512px box, so the button is
          exactly the column's width. Padding inside `max-w-lg` made it 64px
          narrower than the cards above it. The gutter is the page token, the
          same one both hosts pad the column with. */}
      <StickyOnboardingActionBar
        contentClassName="box-content max-w-lg px-[var(--tm-page-px)] pt-3"
        above={saveLine ? (
          <div className="mx-auto box-content max-w-lg px-[var(--tm-page-px)] pb-1 pt-3">
            <WeaveLoom align="inline" lines={[saveLine]} settled={false} />
          </div>
        ) : null}
      >
        <StepActions
          primaryLabel={isLast ? "Go to Market" : "Continue"}
          primaryDisabled={
            isLast
              ? !canSubmit
              : (step === "work" && selected.length === 0) || (step === "level" && !seniority)
          }
          /* The block is stated, not implied by a dead button. A disabled
             control with no reason beside it is the state the user cannot
             act on. A failed save rides the same slot: above the button, on
             the column's left edge, read before the next press.
             `canSubmit` is false while the save is in flight, and that used
             to fall through to "Claim your Myro name" on a name already claimed. */
          note={
            error ? <span role="alert" className="text-[var(--tm-danger)]">{error}</span>
            : saveLine ? null
            : isLast && !canSubmit
              ? !selected.length ? "No role yet. Myro searches on the work."
                : !seniority ? "No level yet."
                  : "Claim your Myro name to finish."
              : step === "work" && selected.length === 0
                ? "Pick at least one. This is what Myro searches on."
                : null
          }
          onPrimary={isLast ? () => void submit() : () => goTo(at + 1)}
          secondaryLabel={
            skippable
              ? "Skip for now"
              : onForward && isLast
                ? "Leave this as it is"
                : !isLast && canSubmit && ninjaClaimed && !onForward
                  ? "Go to Market"
                  : null
          }
          onSecondary={
            skippable
              ? () => goTo(at + 1)
              : onForward && isLast
                ? onForward
                : !isLast && canSubmit && ninjaClaimed && !onForward
                  ? () => void submit()
                  : undefined
          }
        />
      </StickyOnboardingActionBar>
    </section>
  )
}
