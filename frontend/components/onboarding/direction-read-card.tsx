"use client"

/**
 * Myro's read of the CV as a direction: the answer Direction opens on.
 *
 * 5 of the 6 people who uploaded, scored and still had no jobs (Dec 2026) had
 * started the five-step wizard and left it; no save failed. This card is the
 * whole direction on one screen, so finishing is one tap. It only shows: the
 * buttons that confirm or change it belong to the step around it.
 *
 * The roles are labels, not controls (no hover, no accent). The one control is
 * the level, and only when the CV does not state it: Myro never guesses a level.
 */

import type { DirectionRead, TargetSeniority } from "@/lib/api"
import { SENIORITY_LABEL } from "@/lib/career-skill-path"
import { formatCount } from "@/lib/format"
import { cn } from "@/lib/utils"

type Level = Exclude<TargetSeniority, "any">

type Props = {
  read: DirectionRead
  seniority: TargetSeniority | null
  onSeniority: (value: Level) => void
  /** The Myro name the tap will claim; null once it is already theirs. */
  publicName: string | null
}

export function DirectionReadCard({ read, seniority, onSeniority, publicName }: Props) {
  const open = read.families.reduce((sum, family) => sum + family.open_count, 0)
  const level = seniority && seniority !== "any" ? seniority : null
  const asksLevel = read.seniority === null

  return (
    <div className="tm-card p-4 sm:p-5">
      <p className="font-mono text-[length:var(--tm-fs-micro)] uppercase tracking-[0.14em] text-[var(--tm-text-muted)]">
        From your CV
      </p>
      <ul className="mt-3 flex flex-wrap gap-2" aria-label="Roles">
        {read.families.map((family) => (
          <li
            key={family.family}
            className="rounded-md border border-[var(--tm-border)] px-3 py-1.5 text-base text-[var(--tm-text)]"
          >
            {family.family}
          </li>
        ))}
      </ul>

      <dl className="mt-4 grid grid-cols-[auto_1fr] items-baseline gap-x-4 gap-y-2 text-sm">
        <dt className="text-[var(--tm-text-muted)]">Level</dt>
        <dd className="text-[var(--tm-text)]">
          {asksLevel ? (
            <div className="flex flex-wrap gap-2" role="group" aria-label="Level">
              {(Object.keys(SENIORITY_LABEL) as Level[]).map((key) => (
                <button
                  key={key}
                  type="button"
                  onClick={() => onSeniority(key)}
                  aria-pressed={level === key}
                  className={cn(
                    "tm-control-focus min-h-11 cursor-pointer rounded-md border px-3 text-sm",
                    level === key
                      ? "border-[var(--tm-interactive)] bg-[var(--tm-interactive)] text-[var(--tm-interactive-fg)]"
                      : "border-[var(--tm-border)] bg-[var(--tm-surface)] text-[var(--tm-text-muted)]",
                  )}
                >
                  {SENIORITY_LABEL[key]}
                </button>
              ))}
            </div>
          ) : level ? SENIORITY_LABEL[level] : null}
        </dd>
        <dt className="text-[var(--tm-text-muted)]">Where</dt>
        <dd className="text-[var(--tm-text)]">
          {read.locations.length > 0 ? read.locations.join(", ") : "Anywhere"}
        </dd>
        <dt className="text-[var(--tm-text-muted)]">Open now</dt>
        <dd className="font-mono text-[var(--tm-text)]">{formatCount(open)} roles</dd>
        {publicName ? (
          <>
            <dt className="text-[var(--tm-text-muted)]">Myro name</dt>
            <dd className="font-mono text-[var(--tm-text)]">{publicName}</dd>
          </>
        ) : null}
      </dl>

      {read.reason ? (
        <p className="mt-4 text-pretty text-sm leading-6 text-[var(--tm-text-muted)]">{read.reason}</p>
      ) : null}
    </div>
  )
}
