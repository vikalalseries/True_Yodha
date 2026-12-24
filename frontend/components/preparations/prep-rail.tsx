"use client"

/**
 * PrepRail — the standing column of Unified Prep v2 (artboard 2b).
 *
 *   Prep · N live            every room, with its four pips, then the
 *                            target-role room (ONE_PREP P1)
 *   Skills your rooms ask for  the asks across rooms; a row opens its room at
 *                            step 2 on that skill (ONE_PREP P4, was Skill Path)
 *   Training by Finlatics    all eleven, best match first, each opening in the
 *                            main column (ONE_PREP P4; was three + "All 11")
 *
 * The pips are the whole idea: the same four steps the room shows, at a glance,
 * for every room at once. A room the user has not opened reads as four empty
 * pips, which is true — the ladder never infers progress from an unread room.
 */

import Link from "next/link"
import type { ApplicationResponse, LadderRoom, PrepLadderResponse } from "@/lib/api"
import { displayJobTitle } from "@/lib/jobs/clean-title"
import { CompanyAvatar, STAGE_META } from "@/components/cv/builder/library-shared"
import { ROLE_ROOM_ID, type RoleRoom } from "./role-room-model"
import { AsksRail } from "./asks-rail"
import type { RoomAsk } from "./room-asks"
import { TrainingPicker, type ShelfRow } from "./training-shelf"
import { STEP_LABELS, STEP_LEGEND, roomStage } from "./prep-model"
import { prepHref } from "@/lib/prep-href"

function StepPips({ steps, className }: { steps: number[]; className: string }) {
  return (
    <span className={className} aria-hidden>
      {STEP_LABELS.map((label, index) => (
        <span key={label} data-state={steps[index] ?? 0} />
      ))}
    </span>
  )
}

function RoomRow({
  app,
  room,
  selected,
  onOpen,
}: {
  app: ApplicationResponse
  room: LadderRoom | undefined
  selected: boolean
  onOpen: (href: string) => void
}) {
  const steps = room?.steps ?? [0, 0, 0, 0]
  const meta = STAGE_META[app.status]
  const stage = meta?.label ?? app.status
  // A closed room has no ladder — the ladder covers live rooms only. Rendering
  // it at 0% with four empty pips would say "you never prepared" about a job
  // that is simply over, and the reader would have no way to tell the two
  // apart. Closed rooms keep their place and drop the progress claim.
  const closed = roomStage(app.status) === "closed"
  const href = `/preparations/${encodeURIComponent(app.job_id)}`
  return (
    <Link
      href={href}
      // A plain left click opens the room in place — same screen, same read, no
      // route change. Modified clicks and middle clicks fall through to the
      // href, so "open in a new tab" still works.
      onClick={(event) => {
        if (
          event.defaultPrevented || event.button !== 0 ||
          event.metaKey || event.ctrlKey || event.shiftKey || event.altKey
        ) return
        event.preventDefault()
        onOpen(href)
      }}
      className={[
        "prp-lroom tm-control-focus",
        selected ? "is-open" : "",
        closed ? "is-closed" : "",
      ].filter(Boolean).join(" ")}
      aria-current={selected ? "true" : undefined}
    >
      <span className="prp-lroom-top">
        <CompanyAvatar name={app.company ?? "?"} size={28} />
        <span className="prp-lroom-main">
          <span className="prp-lroom-role">{displayJobTitle(app.title, app.company)}</span>
          <span className="prp-lroom-meta">
            {app.company ?? "Unknown company"} · {stage}
          </span>
        </span>
        {closed ? null : (
          <span className="prp-lroom-pct" data-lead={steps.filter((s) => s === 2).length >= 2}>
            {room ? `${room.pct}%` : "··"}
          </span>
        )}
      </span>
      {closed ? null : <StepPips steps={steps} className="prp-lroom-pips" />}
    </Link>
  )
}

/** The target-role room's row: practise before any job is saved
 *  (ARCHITECTURE_ONE_PREP.md P1). Same shape as a job room's row. */
function RoleRow({
  room,
  selected,
  onOpen,
}: {
  room: RoleRoom
  selected: boolean
  onOpen: (href: string) => void
}) {
  return (
    <Link
      href={prepHref()}
      onClick={(event) => {
        if (
          event.defaultPrevented || event.button !== 0 ||
          event.metaKey || event.ctrlKey || event.shiftKey || event.altKey
        ) return
        event.preventDefault()
        onOpen(prepHref())
      }}
      className={["prp-lroom tm-control-focus", selected ? "is-open" : ""].filter(Boolean).join(" ")}
      aria-current={selected ? "true" : undefined}
    >
      <span className="prp-lroom-top">
        <CompanyAvatar name={room.title} size={28} />
        <span className="prp-lroom-main">
          <span className="prp-lroom-role">{room.title}</span>
          <span className="prp-lroom-meta">Your target role · practise before you save a job</span>
        </span>
        <span className="prp-lroom-pct" data-lead={room.steps.filter((s) => s === 2).length >= 2}>
          {room.pct}%
        </span>
      </span>
      <StepPips steps={room.steps} className="prp-lroom-pips" />
    </Link>
  )
}

export function PrepRail({
  apps,
  ladder,
  selectedJobId,
  live,
  onOpenRoom,
  role,
  asks,
  carried,
  training,
  programId,
  onOpenProgram,
}: {
  apps: ApplicationResponse[]
  ladder: PrepLadderResponse | undefined
  selectedJobId: string | null
  live: number
  onOpenRoom: (href: string) => void
  /** The target-role room, when a target role is set. */
  role: RoleRoom | null
  /** Skills the rooms still ask for (ONE_PREP P4). */
  asks: RoomAsk[]
  /** Skills from saved jobs whose listings were unloaded (Carried Asks). */
  carried: RoomAsk[]
  /** All eleven programmes, best match first. */
  training: ShelfRow[]
  /** The Finlatics programme open in the main column, if any. */
  programId: string | null
  onOpenProgram: (programId: string) => void
}) {
  const byJob = new Map((ladder?.rooms ?? []).map((room) => [room.job_id, room]))

  return (
    <aside className="mc-ws-rail prp-rail" aria-label="Your rooms, the skills they ask for and training">
      <div className="mc-rail">
        <div className="prp-rail-head">
          <div className="prp-rail-title">
            <h1>Preparation</h1>
            {live > 0 ? <span className="prp-rail-live">{live} live</span> : null}
          </div>
          <p className="prp-rail-sub">Four steps a room. A cleared step counts in every room.</p>
          {/* The legend keys the pip columns. With no rooms it keys nothing. */}
          {apps.length > 0 || role ? (
            <div className="prp-legend">
              {STEP_LEGEND.map((label) => (
                <span className="prp-legend-col" key={label}>
                  <span className="prp-legend-label">{label}</span>
                  <span className="prp-legend-bar" aria-hidden />
                </span>
              ))}
            </div>
          ) : null}
        </div>

        {apps.length > 0 || role ? (
          <div className="prp-lrooms">
            {apps.map((app) => (
              <RoomRow
                key={app.job_id}
                app={app}
                room={byJob.get(app.job_id)}
                selected={app.job_id === selectedJobId}
                onOpen={onOpenRoom}
              />
            ))}
            {role ? (
              <RoleRow room={role} selected={selectedJobId === ROLE_ROOM_ID} onOpen={onOpenRoom} />
            ) : null}
          </div>
        ) : null}

        <AsksRail asks={asks} carried={carried} onOpen={onOpenRoom} />
        <TrainingPicker rows={training} selectedId={programId} onSelect={onOpenProgram} />
      </div>
    </aside>
  )
}
