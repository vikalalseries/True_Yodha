"use client"

import { useState } from "react"
import { keepPreviousData, useQuery } from "@tanstack/react-query"
import { LoaderCircle, Search } from "lucide-react"
import { Button } from "@/components/ui/button"
import { emitLoopStep, jobs, type RoleDoorJob } from "@/lib/api"
import { formatCount, formatRelativeAge } from "@/lib/format"
import { cn } from "@/lib/utils"

const SHOWN = 6

interface Props {
  token: string
  /** The job whose upload is armed, drawn as chosen. */
  armedJobId: string | null
  /** "Upload CV for this job": the owner opens the file chooser, synchronously. */
  onUploadFor: (job: RoleDoorJob) => void
}

type Pick = { role: string } | { q: string } | null

/**
 * The first screen's jobs: pick a role, see who is hiring for it now, and
 * start the upload from the job you want (services/role_door).
 */
export function RoleDoor({ token, armedJobId, onUploadFor }: Props) {
  const [pick, setPick] = useState<Pick>(null)
  const [typing, setTyping] = useState(false)
  const [typed, setTyped] = useState("")
  const [shown, setShown] = useState(SHOWN)
  const [open, setOpen] = useState<string | null>(null)

  const door = useQuery({
    queryKey: ["onboarding", "door", pick],
    queryFn: () => jobs.door(token, pick ?? {}),
    placeholderData: keepPreviousData,
    staleTime: 5 * 60_000,
    retry: 1,
  })
  const data = door.data
  const pressed = pick && "q" in pick ? null : data?.role ?? null

  function choose(next: Pick, subject: string) {
    setPick(next)
    setShown(SHOWN)
    setOpen(null)
    emitLoopStep(token, "upload_role", subject, "onboarding")
  }

  function search() {
    const q = typed.trim()
    if (q.length < 2) return
    choose({ q }, "typed")
  }

  return (
    <section aria-labelledby="role-door-title" className="mt-8">
      <h2 id="role-door-title" className="text-sm font-medium text-[var(--tm-text-muted)]">Pick a role</h2>
      {/* One swipeable row on a phone, so the jobs start on the first screen;
          wraps from sm up, where the row has room. */}
      <div className="-mx-5 mt-3 flex gap-2 overflow-x-auto px-5 pb-1 [scrollbar-width:none] sm:mx-0 sm:flex-wrap sm:overflow-visible sm:px-0">
        {(data?.roles ?? []).map((role) => (
          <button
            key={role.slug}
            type="button"
            aria-pressed={pressed === role.slug}
            onClick={() => { setTyping(false); choose({ role: role.slug }, role.slug) }}
            className={cn(
              "tm-control-focus min-h-11 shrink-0 cursor-pointer whitespace-nowrap rounded-md border px-3 text-sm",
              pressed === role.slug
                ? "border-[var(--tm-interactive)] bg-[var(--tm-interactive)] text-[var(--tm-interactive-fg)]"
                : "border-[var(--tm-border)] bg-[var(--tm-surface)] text-[var(--tm-text-muted)] hover:border-[var(--tm-interactive)] hover:text-[var(--tm-text)]",
            )}
          >
            {role.label}
          </button>
        ))}
        {data && (
          <button
            type="button"
            aria-pressed={typing}
            onClick={() => setTyping(true)}
            className={cn(
              "tm-control-focus min-h-11 shrink-0 cursor-pointer whitespace-nowrap rounded-md border px-3 text-sm",
              typing
                ? "border-[var(--tm-interactive)] text-[var(--tm-text)]"
                : "border-[var(--tm-border)] bg-[var(--tm-surface)] text-[var(--tm-text-muted)] hover:border-[var(--tm-interactive)] hover:text-[var(--tm-text)]",
            )}
          >
            Other role
          </button>
        )}
      </div>

      {typing && (
        <form className="mt-3 flex gap-2" onSubmit={(event) => { event.preventDefault(); search() }}>
          <label htmlFor="role-door-q" className="sr-only">Role</label>
          <input
            id="role-door-q"
            autoFocus
            value={typed}
            onChange={(event) => setTyped(event.target.value)}
            maxLength={80}
            placeholder="Supply chain analyst"
            className="tm-control-focus min-h-11 min-w-0 flex-1 rounded-md border border-[var(--tm-border)] bg-[var(--tm-surface)] px-3 text-base text-[var(--tm-text)] placeholder:text-[var(--tm-text-faint)]"
          />
          <Button type="submit" variant="outline" className="min-h-11" aria-label="Find jobs">
            <Search className="size-4" strokeWidth={1.5} aria-hidden="true" />
          </Button>
        </form>
      )}

      <div aria-live="polite" className="mt-4">
        {door.isPending ? (
          <p className="flex items-center gap-2 text-sm text-[var(--tm-text-muted)]">
            <LoaderCircle className="size-4 animate-spin" strokeWidth={1.5} aria-hidden="true" /> Finding live jobs
          </p>
        ) : door.isError ? (
          <p role="alert" className="text-sm text-[var(--tm-danger)]">
            Jobs did not load. <button type="button" className="tm-link cursor-pointer underline" onClick={() => void door.refetch()}>Try again</button>
          </p>
        ) : data && data.total === 0 ? (
          <p className="text-sm text-[var(--tm-text-muted)]">No live jobs for that role. Try another.</p>
        ) : data ? (
          <p className={cn("text-sm text-[var(--tm-text-muted)]", door.isFetching && "opacity-60")}>
            <span className="font-mono tabular-nums text-[var(--tm-text)]">{data.capped ? `${formatCount(data.total)}+` : formatCount(data.total)}</span> jobs open now
          </p>
        ) : null}
      </div>

      {data && data.jobs.length > 0 && (
        <ul className={cn("mt-2 grid items-start gap-2 sm:grid-cols-2", door.isFetching && "opacity-60")}>
          {data.jobs.slice(0, shown).map((job) => (
            <DoorRow
              key={job.job_id}
              token={token}
              job={job}
              armed={armedJobId === job.job_id}
              open={open === job.job_id}
              onToggle={() => {
                const next = open === job.job_id ? null : job.job_id
                setOpen(next)
                if (next) emitLoopStep(token, "upload_job_open", job.job_id, "onboarding")
              }}
              onUpload={() => {
                emitLoopStep(token, "upload_job_cv", job.job_id, "onboarding")
                onUploadFor(job)
              }}
            />
          ))}
        </ul>
      )}
      {data && data.jobs.length > shown && (
        <Button type="button" variant="ghost" className="mt-2 min-h-11 w-full" onClick={() => setShown((n) => n + SHOWN)}>
          Show more
        </Button>
      )}
    </section>
  )
}

function place(job: RoleDoorJob): string | null {
  if (job.location_mode === "remote") return "Remote"
  return job.location_city || job.location_country
}

function DoorRow({ token, job, armed, open, onToggle, onUpload }: {
  token: string
  job: RoleDoorJob
  armed: boolean
  open: boolean
  onToggle: () => void
  onUpload: () => void
}) {
  const description = useQuery({
    queryKey: ["onboarding", "door", "description", job.job_id],
    queryFn: () => jobs.jobDescription(token, job.job_id),
    enabled: open,
    staleTime: Infinity,
  })
  const seen = job.first_seen ? Date.parse(job.first_seen) : NaN
  const meta = [job.company, place(job), Number.isFinite(seen) ? formatRelativeAge(seen) : null].filter(Boolean).join(" · ")

  return (
    <li className={cn("min-w-0 rounded-md border bg-[var(--tm-surface)] p-3", armed ? "border-[var(--tm-interactive)]" : "border-[var(--tm-border)]")}>
      <p className="truncate text-sm font-medium text-[var(--tm-text)]" title={job.title}>{job.title}</p>
      <p className="mt-0.5 truncate text-xs text-[var(--tm-text-muted)]">{meta}</p>
      {open && (
        <div className="mt-3 border-t border-[var(--tm-border-soft)] pt-3 text-sm leading-6 text-[var(--tm-text-muted)]">
          {description.isPending ? (
            <LoaderCircle className="size-4 animate-spin" strokeWidth={1.5} aria-label="Loading the job" />
          ) : description.isError ? (
            <p>The job did not load.</p>
          ) : (
            <p className="line-clamp-[12] whitespace-pre-line">{description.data?.job_description}</p>
          )}
        </div>
      )}
      <div className="mt-3 flex items-center justify-between gap-2">
        <Button type="button" variant="ghost" className="min-h-11 px-2" aria-expanded={open} onClick={onToggle}>
          {open ? "Hide the job" : "See the job"}
        </Button>
        <Button type="button" variant={armed ? "solid" : "outline"} className="min-h-11" onClick={onUpload}>
          Upload CV for this job
        </Button>
      </div>
    </li>
  )
}
