/**
 * The step-2 row a link's skill names (ARCHITECTURE_ONE_PREP.md P7).
 *
 * A link may ask for a skill the room does not list — a job card's gap chip, a
 * score lever. It becomes a row of its own, with the level held read from the
 * practice ladder (`GET /upskilling/skills`). A skill nobody has practised is
 * not on that ladder yet; its first press writes the drill (#80), so the row
 * offers it from the start. The room never claims to ask for it.
 */
import type { LevelRow, UpskillingSkill } from "@/lib/api"

/** A row the link asked for that the room does not ask for itself. */
export type ShownRow = LevelRow & { unasked?: true }

export const norm = (value: string) => value.trim().toLowerCase()

/** The row a link's skill names: one of the room's own, or one read from the
 *  practice ladder. `undefined` while the ladder is still being read. */
export function askedRow(
  rows: LevelRow[],
  focusKey: string | null,
  ladder: UpskillingSkill[] | undefined,
): { key: string; extra: ShownRow | null } | null | undefined {
  const wanted = focusKey ? norm(focusKey) : ""
  if (!wanted) return null
  const own = rows.find((r) => norm(r.key) === wanted || norm(r.name) === wanted)
  if (own) return { key: own.key, extra: null }
  if (!ladder) return undefined
  const skill = ladder.find((s) => norm(s.skill_key) === wanted || norm(s.display_name) === wanted)
  if (!skill) {
    const key = focusKey!.trim()
    return { key, extra: { name: key, key, held: 0, required: 1, has_drill: true, unasked: true } }
  }
  return {
    key: skill.skill_key,
    extra: {
      name: skill.display_name,
      key: skill.skill_key,
      held: skill.cleared_level,
      required: skill.next_level,
      has_drill: true,
      unasked: true,
    },
  }
}
