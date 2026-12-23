/**
 * Waiting for a drill that is being written (#80, `skill_drill` on the server).
 *
 * The server says ready, building or idle. Idle after a press means the build
 * stopped short, and pressing again starts another. A poll that fails to reach
 * the server is not an answer, so it is asked again until the time is up.
 */
import type { DrillState } from "@/lib/api"

export const POLL_MS = 1_500
/** Just past the server's own limit for one build (`skill_drill.LEASE_SECONDS`). */
export const GIVE_UP_MS = 125_000

export type DrillWait = "ready" | "failed" | "left"

/** `left` says whether the person is still waiting here; it is asked around
 *  every read, so a closed row stops the polling and opens nothing. */
export async function waitForDrill(
  read: () => Promise<DrillState>,
  left: () => boolean,
  sleep: (ms: number) => Promise<void> = (ms) => new Promise((done) => setTimeout(done, ms)),
): Promise<DrillWait> {
  for (let waited = 0; waited < GIVE_UP_MS; waited += POLL_MS) {
    await sleep(POLL_MS)
    if (left()) return "left"
    const state = await read().catch(() => null)
    if (left()) return "left"
    if (state === "ready") return "ready"
    if (state === "idle") return "failed"
  }
  return "failed"
}
