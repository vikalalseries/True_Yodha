/**
 * The career agent: a separate service (repo `career-agent`) that takes the
 * person's own Myro login. It is open to everyone for now and can be locked to
 * people who bought a pack; `isOpen` is how a page finds out before it draws
 * anything.
 *
 * With `NEXT_PUBLIC_COACH_URL` unset there is no coach: `coachConfigured` is
 * false and nothing here is called.
 */
import { ApiError, classifyError } from "./api-error"

const COACH_URL = (process.env.NEXT_PUBLIC_COACH_URL ?? "").trim().replace(/\/$/, "")
export const coachConfigured = COACH_URL !== ""

/** Marking reads the answer with a model, and tries a second one if the first stalls. */
const TIMEOUT_MS = 40_000

export type CoachVerdict = "ready" | "close" | "weak"
export type CoachMark = "answers_it" | "your_part" | "specific" | "result"

export interface CoachQuestion {
  id: string
  text: string
}

export interface CoachToday {
  question: CoachQuestion | null
  next_due: string | null
  last_time?: { fix: string } | null
}

export interface CoachStoryCard {
  kind: "save_story"
  title: string
  job_id: string | null
  requirement: string
}

export interface CoachOpenCard {
  kind: "open"
  title: string
  href: string
}

export interface CoachReview {
  marks: Record<CoachMark, 0 | 1 | 2>
  verdict: CoachVerdict
  good: string
  fix: string
  better: string
  next_due: string
  moved_room: boolean
  cards: (CoachStoryCard | CoachOpenCard)[]
}

type Fetch = (url: string, init: RequestInit) => Promise<Response>

async function call<T>(
  token: string,
  path: string,
  body?: unknown,
  io: { url: string; fetch: Fetch } = { url: COACH_URL, fetch: (url, init) => fetch(url, init) },
): Promise<T> {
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
  if (!res.ok) {
    const said: unknown = await res.json().catch(() => null)
    const detail = said && typeof said === "object" && "detail" in said ? said.detail : null
    throw new ApiError(typeof detail === "string" ? detail : "That did not go through. Try again.", {
      status: res.status,
      kind: "http",
    })
  }
  return (await res.json()) as T
}

export const coach = {
  /** False for a person it is not open to. Anything else that goes wrong throws. */
  isOpen: async (token: string, io?: Parameters<typeof call>[3]): Promise<boolean> => {
    try {
      return (await call<{ open: boolean }>(token, "/open", undefined, io)).open
    } catch (err) {
      if (err instanceof ApiError && err.status === 403) return false
      throw err
    }
  },
  today: (token: string, jobId: string | null, another: boolean) => {
    const params = new URLSearchParams()
    if (jobId) params.set("job_id", jobId)
    if (another) params.set("another", "true")
    return call<CoachToday>(token, `/today?${params}`)
  },
  practise: (token: string, question: string, answer: string, io?: Parameters<typeof call>[3]) =>
    call<CoachReview>(token, "/practice", { question, answer }, io),
  saveStory: (token: string, card: CoachStoryCard, answer: string) =>
    call<{ done: string }>(token, "/tap", { ...card, answer }),
}
