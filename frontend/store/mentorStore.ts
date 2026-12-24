import { create } from "zustand"

import { ApiError } from "@/lib/api-error"
import { dataKeys } from "@/lib/domain-data"
import { formatDate } from "@/lib/format"
import { trackKeys } from "@/lib/hooks/use-tracks"
import {
  jobInView,
  mentor,
  type MentorCard,
  type MentorMessage,
  type MentorQuestion,
  type MentorReview,
} from "@/lib/mentor"
import { preflightKeys } from "@/lib/preflight/use-order"
import { queryClient } from "@/lib/query-client"

/**
 * The one conversation with Myro Mentor, whichever page you are on.
 *
 * It lives here and not in the panel so it outlives the panel: an answer you are
 * waiting for still lands if you close it or move to another page. The active
 * tab's thread persists in `sessionStorage` per user (no server transcript).
 * Mentor keeps marks and dates; nobody stores your answer words.
 *
 * What you type goes to one of two places, and `answering` decides which: with a
 * question picked up it is your answer to it, otherwise it is a question to Mentor.
 */

export type MentorEntry = { id: number } & (
  | { kind: "said"; who: "me" | "mentor"; text: string; cards?: MentorCard[]; failed?: true; retry?: () => void }
  | { kind: "question"; question: MentorQuestion; lastFix: string | null }
  | { kind: "review"; review: MentorReview; question: MentorQuestion; answer: string }
)
type NewEntry = MentorEntry extends infer E ? (E extends { id: number } ? Omit<E, "id"> : never) : never

interface MentorState {
  open: boolean
  entries: MentorEntry[]
  /** What Mentor is doing now, in words. Null when it is your turn. */
  doing: string | null
  answering: MentorQuestion | null
  /** What is typed and not sent. */
  draft: string
  setDraft: (draft: string) => void
  toggle: (token: string, firstName: string | null) => void
  /** Open the Mentor panel and immediately send a seeded prompt (e.g. from MYRO SEARCH "Something off?"). */
  openWithPrompt: (token: string, firstName: string | null, prompt: string) => Promise<void>
  close: () => void
  send: (token: string, text: string) => Promise<void>
  pickUp: (question: MentorQuestion | null) => void
  nextQuestion: (token: string, another: boolean, jobId?: string | null) => Promise<void>
}

const EMPTY = { entries: [], doing: null, answering: null, draft: "" } satisfies Partial<MentorState>
const KEEP = 12
const PERSIST_MAX = 30
const STORAGE_PREFIX = "myro:mentor:v1:"

let nextId = 1
/** Whose conversation this is, and the job its last question came from. */
let owner = ""
let askedFor: string | null = null

function storageKey(person: string): string {
  return `${STORAGE_PREFIX}${person}`
}

/** Restore the current tab's thread across page reloads (ADR #79 A3). Fail-soft in SSR/private mode. */
export function loadPersistedEntries(person: string): MentorEntry[] {
  try {
    if (typeof window === "undefined" || !window.sessionStorage) return []
    const raw = window.sessionStorage.getItem(storageKey(person))
    if (!raw) return []
    const parsed: unknown = JSON.parse(raw)
    if (!Array.isArray(parsed)) return []
    return parsed
      .filter((e): e is MentorEntry => Boolean(e && typeof e === "object" && "kind" in e && "id" in e))
      .slice(-PERSIST_MAX)
  } catch {
    return []
  }
}

export function savePersistedEntries(person: string, entries: MentorEntry[]): void {
  if (!person) return
  try {
    if (typeof window === "undefined" || !window.sessionStorage) return
    const clean = entries.slice(-PERSIST_MAX).map((e) => {
      if (e.kind === "said" && e.retry) {
        const { retry: _omit, ...rest } = e
        return rest
      }
      return e
    })
    window.sessionStorage.setItem(storageKey(person), JSON.stringify(clean))
  } catch {
    // Quota or private-browsing restriction — stay in memory.
  }
}

/** The person a login belongs to. Not the login itself: that is renewed every hour. */
function personOf(token: string): string {
  try {
    const body = token.split(".")[1]!.replace(/-/g, "+").replace(/_/g, "/")
    return (JSON.parse(atob(body)) as { sub: string }).sub
  } catch {
    return token
  }
}

/** The conversation as Mentor reads it back: what was said, and what was asked and marked. */
export function asMessages(entries: MentorEntry[]): MentorMessage[] {
  return entries.flatMap((e): MentorMessage[] => {
    if (e.kind === "said") return e.failed ? [] : [{ role: e.who === "me" ? "user" : "assistant", content: e.text }]
    if (e.kind === "question") return [{ role: "assistant", content: e.question.text }]
    return [{ role: "assistant", content: `Marked ${e.review.verdict}. ${e.review.fix}` }]
  }).slice(-KEEP)
}

export const useMentorStore = create<MentorState>((set, get) => {
  const say = (entry: NewEntry) =>
    set((s) => {
      const entries = [...s.entries, { ...entry, id: nextId++ } as MentorEntry]
      savePersistedEntries(owner, entries)
      return { entries }
    })

  const ensureOwner = (token: string) => {
    const person = personOf(token)
    if (person !== owner) {
      owner = person
      askedFor = null
      const restored = loadPersistedEntries(person)
      const maxId = restored.reduce((m, e) => Math.max(m, e.id), 0)
      if (maxId >= nextId) nextId = maxId + 1
      set({ ...EMPTY, entries: restored })
    }
  }

  /** One thing at a time. A failure is said in the conversation, with a way to try again. */
  async function work(doing: string, run: () => Promise<void>, said = "") {
    if (get().doing !== null) return
    const mine = owner
    set({ doing })
    try {
      await run()
    } catch (err) {
      if (mine !== owner) return
      const status = err instanceof ApiError ? err.status : null
      const locked = status === 403
      // Too short to mark: the same words again would fail again, so they go back in the box.
      const theirs = status === 422
      if (theirs) set({ draft: said })
      say({
        kind: "said",
        who: "mentor",
        text: err instanceof Error ? err.message : "That did not go through. Try again.",
        failed: true,
        cards: locked ? [{ kind: "open", title: "See the packs", href: "/apply-pack" }] : undefined,
        retry: locked || theirs ? undefined : () => void work(doing, run, said),
      })
    } finally {
      if (mine === owner) set({ doing: null })
    }
  }

  return {
    open: false,
    ...EMPTY,

    toggle: (token, firstName) => {
      if (get().open) return set({ open: false })
      ensureOwner(token)
      set({ open: true })
      const first = get().entries.length === 0
      if (first) {
        const hello = firstName ? `Hi ${firstName}.` : "Hi."
        say({ kind: "said", who: "mentor", text: `${hello} Ask me about your jobs, your CV or an interview.` })
      }
      // Only auto-load a job-specific interview question when opened directly on a job/prep view.
      // Global opens stay instant (0ms, never locking the composer behind a background quiz fetch).
      const onScreen = typeof window !== "undefined" ? jobInView(window.location) : null
      if (onScreen && onScreen !== askedFor && !get().answering) void get().nextQuestion(token, false)
    },

    openWithPrompt: async (token, firstName, prompt) => {
      ensureOwner(token)
      set({ open: true, answering: null })
      if (get().entries.length === 0) {
        const hello = firstName ? `Hi ${firstName}.` : "Hi."
        say({ kind: "said", who: "mentor", text: `${hello} Ask me about your jobs, your CV or an interview.` })
      }
      await get().send(token, prompt)
    },

    close: () => set({ open: false }),

    setDraft: (draft) => set({ draft }),

    pickUp: (question) => set({ answering: question }),

    nextQuestion: (token, another, jobId = null) =>
      work("Finding your question", async () => {
        const mine = owner
        const targetJob = jobId ?? (typeof window !== "undefined" ? jobInView(window.location) : null)
        askedFor = targetJob
        const today = await mentor.today(token, targetJob, another)
        if (mine !== owner) return
        if (today.question) {
          say({ kind: "question", question: today.question, lastFix: today.last_time?.fix ?? null })
        } else if (today.needs === "role") {
          say({
            kind: "said",
            who: "mentor",
            text: "Pick the role you want and I can ask you real interview questions for it.",
            cards: [{ kind: "open", title: "Pick a role", href: "/onboarding", primary: true }],
          })
        } else if (today.next_due) {
          say({
            kind: "said",
            who: "mentor",
            text: `You have done today's question. The next one comes ${formatDate(today.next_due, "weekday")}.`,
            cards: [{ kind: "practise", title: "Another question", job_id: targetJob ?? undefined }],
          })
        }
      }),

    send: async (token, text) => {
      const said = text.trim()
      if (!said || get().doing !== null) return
      const question = get().answering
      const mine = owner
      say({ kind: "said", who: "me", text: said })
      set({ draft: "" })

      if (!question) {
        const messages = asMessages(get().entries)
        return work("Looking at where you are", async () => {
          const got = await mentor.ask(token, messages, jobInView(window.location), (doing) => {
            if (mine === owner) set({ doing })
          })
          if (mine === owner) say({ kind: "said", who: "mentor", text: got.reply, cards: got.cards })
        })
      }

      return work("Reading your answer", async () => {
        const review = await mentor.mark(token, question.id, said)
        if (mine !== owner) return
        set({ answering: null })
        const cards = review.cards.map((c) => (c.kind === "save_story" ? { ...c, answer: said } : c))
        say({ kind: "review", review: { ...review, cards }, question, answer: said })
        void queryClient.invalidateQueries({ queryKey: dataKeys.mentorDue() })
        if (review.moved_room) void refresh("save_story")
      }, said)
    },
  }
})

/** Query keys that must refetch after a confirmed Mentor card lands. */
export function refreshKeysFor(kind: MentorCard["kind"]): readonly (readonly string[])[] {
  if (kind === "remember") return [["userMemory"], preflightKeys.order()]
  if (kind === "follow_company") return [["followedCompanies"], dataKeys.jobs(), ["jobFeed"]]
  if (kind === "update_targets") {
    return [
      preflightKeys.order(),
      preflightKeys.price(),
      dataKeys.profile(),
      trackKeys.all(),
      dataKeys.jobs(),
      ["jobFeed"],
    ]
  }
  if (kind === "manage_track") return [trackKeys.all(), dataKeys.jobs(), ["jobFeed"]]
  if (kind === "edit_master_cv") {
    return [
      ["cvVersions"],
      ["cvStructured"],
      ["userMemory"],
      ["careerReservoirProfile"],
      ["personaCanvas"],
      dataKeys.profile(),
    ]
  }
  return [dataKeys.prepLadder(), dataKeys.applications(), ["jd-coverage"], ["prep-rehearsal"]]
}

/** What a change made here has to be read again elsewhere. */
export async function refresh(kind: MentorCard["kind"]): Promise<void> {
  const keys = refreshKeysFor(kind)
  await Promise.all(keys.map((queryKey) => queryClient.invalidateQueries({ queryKey: [...queryKey] })))
}
