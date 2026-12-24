/**
 * Myro Mentor: the career agent, a standalone service (`/career-agent` inside
 * `True_Yodha`) that takes the person's own Myro login.
 *
 * With `NEXT_PUBLIC_MENTOR_URL` unset there is no Mentor: `mentorConfigured` is
 * false, no button is drawn and nothing here is called.
 */
import { ApiError, classifyError } from "./api-error"

const MENTOR_URL = (process.env.NEXT_PUBLIC_MENTOR_URL ?? "").trim().replace(/\/$/, "")
export const mentorConfigured = MENTOR_URL !== ""

/** An answer can take four model calls, and each may fall to a second model. */
const TIMEOUT_MS = 60_000

export type MentorVerdict = "ready" | "close" | "weak"
export type MentorMark = "answers_it" | "your_part" | "specific" | "result"

export interface MentorQuestion {
  id: string
  text: string
}

export interface MentorToday {
  question: MentorQuestion | null
  next_due: string | null
  /** What is missing when there is nothing to ask: "role" is a target role. */
  needs?: "role" | null
  last_time?: { fix: string } | null
}

export interface MentorDue {
  due: boolean
  due_count: number
  done_today: number
  next_due: string | null
}

/** A button under an answer. `practise`, `open`, `apply_job`, and `run_search` act here; the rest change something in Myro via `/tap`. */
export type MentorCard =
  | { kind: "practise"; title: string; job_id?: string; primary?: boolean }
  | { kind: "open"; title: string; href: string; primary?: boolean }
  | {
      kind: "apply_job"
      title: string
      job_id: string
      job_title?: string
      company?: string | null
      source_url?: string | null
      listing_venue?: "career_page" | "myro" | null
      listing_confidence?: "active" | "uncertain" | "likely_closed" | "closed" | null
      primary?: boolean
    }
  | { kind: "run_search"; title: string; primary?: boolean }
  | { kind: "save_job"; title: string; job_id: string; primary?: boolean }
  | {
      kind: "set_stage"
      title: string
      job_id: string
      stage: "applied" | "interviewing" | "rejected" | "offer" | "ghosted"
      /** The day of the interview, when they named one. */
      on: string | null
      primary?: boolean
    }
  | { kind: "follow_company"; title: string; company: string; primary?: boolean }
  | { kind: "remember"; title: string; fact: string; primary?: boolean }
  | { kind: "save_story"; title: string; job_id: string | null; requirement: string; answer?: string; primary?: boolean }
  | { kind: "update_targets"; title: string; payload: Record<string, unknown>; primary?: boolean }
  | { kind: "manage_track"; title: string; payload: Record<string, unknown>; primary?: boolean }
  | { kind: "edit_master_cv"; title: string; payload: Record<string, unknown>; primary?: boolean }

export interface MentorReview {
  marks: Record<MentorMark, 0 | 1 | 2>
  verdict: MentorVerdict
  good: string
  fix: string
  better: string
  next_due: string
  moved_room: boolean
  cards: MentorCard[]
}

export interface MentorMessage {
  role: "user" | "assistant"
  content: string
}

export interface MentorReply {
  reply: string
  cards: MentorCard[]
}

type Io = { url: string; fetch: (url: string, init: RequestInit) => Promise<Response> }
const LIVE: Io = { url: MENTOR_URL, fetch: (url, init) => fetch(url, init) }

async function send(token: string, path: string, body: unknown, io: Io): Promise<Response> {
  let res: Response
  try {
    res = await io.fetch(`${io.url}${path}`, {
      method: body === undefined ? "GET" : "POST",
      headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: AbortSignal.timeout(TIMEOUT_MS),
    })
  } catch (err) {
    throw classifyError(err)
  }
  if (res.ok) return res
  const said: unknown = await res.json().catch(() => null)
  const detail = said && typeof said === "object" && "detail" in said ? said.detail : null
  throw new ApiError(typeof detail === "string" ? detail : "That did not go through. Try again.", {
    status: res.status,
    kind: "http",
  })
}

/** The reply arrives as lines: what Mentor is looking up, then the answer. */
async function readReply(res: Response, onDoing: (doing: string) => void): Promise<MentorReply> {
  const reader = res.body?.pipeThrough(new TextDecoderStream()).getReader()
  let rest = ""
  while (reader) {
    const { value, done } = await reader.read()
    if (done) break
    const lines = (rest + value).split("\n")
    rest = lines.pop() ?? ""
    for (const line of lines) {
      if (!line) continue
      const event = JSON.parse(line) as { doing?: string; error?: string } & Partial<MentorReply>
      if (event.doing) onDoing(event.doing)
      if (event.error) throw new ApiError(event.error, { status: 503, kind: "http" })
      if (event.reply !== undefined) return { reply: event.reply, cards: event.cards ?? [] }
    }
  }
  throw new ApiError("Mentor stopped halfway. Ask again.", { kind: "network" })
}

export const mentor = {
  due: async (token: string, io = LIVE): Promise<MentorDue> =>
    (await send(token, "/due", undefined, io)).json(),
  today: async (token: string, jobId: string | null, another: boolean, io = LIVE): Promise<MentorToday> => {
    const params = new URLSearchParams()
    if (jobId) params.set("job_id", jobId)
    if (another) params.set("another", "true")
    return (await send(token, `/today?${params}`, undefined, io)).json()
  },
  mark: async (token: string, question: string, answer: string, io = LIVE): Promise<MentorReview> =>
    (await send(token, "/practice", { question, answer }, io)).json(),
  ask: async (
    token: string,
    messages: MentorMessage[],
    jobId: string | null,
    onDoing: (doing: string) => void,
    io = LIVE,
  ): Promise<MentorReply> => readReply(await send(token, "/ask", { messages, job_id: jobId }, io), onDoing),
  /** The person pressed a card that changes something. Answers with what the button now says. */
  tap: async (token: string, card: MentorCard, io = LIVE): Promise<string> =>
    ((await (await send(token, "/tap", card, io)).json()) as { done: string }).done,
}

/** The job on screen, from the address alone: a Prep room, a tailored CV, an open job. */
export function jobInView({ pathname, search }: { pathname: string; search: string }): string | null {
  const room = /^\/preparations\/([^/]+)/.exec(pathname)?.[1]
  if (room) return room === "role" ? null : decodeURIComponent(room)
  if (!/^\/(cv|market|collections)\b/.test(pathname)) return null
  return new URLSearchParams(search).get("jobId")
}
