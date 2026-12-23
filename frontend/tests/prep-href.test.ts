import assert from "node:assert/strict"
import { execSync } from "node:child_process"
import { readFileSync } from "node:fs"
import test from "node:test"
import { askedRow } from "../components/preparations/asked-row"
import { roomFromUrl } from "../components/preparations/prep-model"
import { topMove } from "../components/preparations/role-room-model"
import type { GapSkill, LevelRow, UpskillingSkill } from "../lib/api"
import { prepHref } from "../lib/prep-href"

const read = (rel: string) => readFileSync(new URL(`../${rel}`, import.meta.url), "utf8")

// ARCHITECTURE_ONE_PREP.md P7: /practice and /skills stop being destinations.

test("one builder names the room, the step and the skill", () => {
  assert.equal(prepHref(), "/preparations/role")
  assert.equal(prepHref({ step: 1 }), "/preparations/role?step=1")
  // A skill is a step-2 ask unless a step is named.
  assert.equal(prepHref({ skill: "SQL" }), "/preparations/role?step=2&skill=SQL")
  assert.equal(prepHref({ jobId: "35047", skill: "SQL" }), "/preparations/35047?step=2&skill=SQL")
  assert.equal(prepHref({ jobId: "35047", step: 2 }), "/preparations/35047?step=2")
  // Blank context is no context.
  assert.equal(prepHref({ jobId: " ", skill: "" }), "/preparations/role")
  const href = prepHref({ jobId: "ext_a/b", skill: "Python (Programming Language)" })
  const [path, search] = href.split("?")
  assert.deepEqual(roomFromUrl(path, search), { jobId: "ext_a/b", step: 2, skill: "Python (Programming Language)" })
})

// A comment that names an old path in markdown backticks is history, not a link.
const COMMENT_LINE = /^[^:]+:\d+:\s*(\*|\/\/|\/\*|\{\/\*)/

// The API clients name server endpoints, not app links: `lib/api.ts` calls the
// backend and `lib/mentor.ts` the Mentor service (its `/practice` marks an answer).
test("no link in the app points at /practice or /skills any more", () => {
  const hits = execSync(
    `git grep -nE "[\\"'\\\`(]/(practice|skills)([?\\"'\\\`)/]|$)" -- app components lib mobile ':!lib/api.ts' ':!lib/mentor.ts' || true`,
    { encoding: "utf8" },
  )
    .split("\n")
    .filter((line) => line && !COMMENT_LINE.test(line))
    .join("\n")
  assert.equal(hits, "", hits)
})

test("the link guard still catches a real link, and only skips comments", () => {
  assert.equal(COMMENT_LINE.test("lib/prep-href.ts:4: * `/practice` and `/skills` stopped"), true)
  assert.equal(COMMENT_LINE.test("app/x.tsx:9:  // was `/skills`"), true)
  assert.equal(COMMENT_LINE.test("app/x.tsx:9:  {/* `/practice` */}"), true)
  assert.equal(COMMENT_LINE.test("app/x.tsx:9:  <Link href={`/practice?skill=${s}`}>"), false)
  assert.equal(COMMENT_LINE.test('app/x.tsx:9:  router.push("/skills")'), false)
})

function row(key: string, held = 0, required = 2): LevelRow {
  return { name: key, key, held, required, has_drill: true }
}

function ladder(skill_key: string, display_name: string, cleared: number, maxBank = 5): UpskillingSkill {
  return {
    skill_id: 1, skill_key, display_name, cleared_level: cleared, next_level: Math.min(cleared + 1, 5),
    assessed_level: cleared, on_cv: false, demand: "none", job_count: 0, max_bank_level: maxBank,
    locked: maxBank === 0,
  }
}

test("a skill the room asks for is marked on its own row, by key or by name", () => {
  const rows = [row("Structured Query Language (SQL)"), row("Excel")]
  rows[0].name = "SQL"
  assert.deepEqual(askedRow(rows, "sql", undefined), { key: "Structured Query Language (SQL)", extra: null })
  assert.equal(askedRow(rows, null, undefined), null)
})

test("a skill the room does not ask for becomes its own row from the practice ladder", () => {
  const rows = [row("Excel")]
  // Still reading the ladder: nothing to show yet.
  assert.equal(askedRow(rows, "Docker", undefined), undefined)
  const asked = askedRow(rows, "docker", [ladder("Docker (Software)", "Docker", 1)])!
  assert.equal(asked.key, "Docker (Software)")
  assert.deepEqual(asked.extra, {
    name: "Docker", key: "Docker (Software)", held: 1, required: 2, has_drill: true, unasked: true,
  })
  // The next level has no questions yet: the first press writes them (#80).
  assert.equal(askedRow(rows, "Docker", [ladder("Docker", "Docker", 2, 2)])!.extra!.has_drill, true)
  // Nobody has practised it, so it is not on the ladder: offered all the same.
  assert.deepEqual(askedRow(rows, " Kubernetes ", [])!.extra, {
    name: "Kubernetes", key: "Kubernetes", held: 0, required: 1, has_drill: true, unasked: true,
  })
})

test("step 2 reads the ladder only when a link named a skill the room lacks", () => {
  const rows = read("components/preparations/level-rows.tsx")
  assert.match(rows, /enabled: !!token && !ownRow/)
  assert.match(rows, /queryKey: dataKeys\.upskillingSkills\(\)/)
})

function gap(skill: string, score_delta: number, job_count_30d = 0): GapSkill {
  return { skill, current_level: 1, target_level: 3, gap_score: 1, job_count_30d, why_it_matters: "", score_delta }
}

test("what moves the score is the biggest honest gain, then the most asked", () => {
  assert.deepEqual(topMove([gap("Excel", 2), gap("SQL", 4.4), gap("Python", 4.4, 30)]), { skill: "Python", gain: 4 })
  // Under a point is noise; 0 was never computed.
  assert.equal(topMove([gap("Excel", 0.6), gap("SQL", 0)]), null)
})

test("the score heads the target-role room's step 1, its move opening step 2", () => {
  const room = read("components/preparations/role-room.tsx")
  assert.match(room, /<ScoreHead token=\{token\} \/>\s*<RoleEvidence/)
  assert.match(room, /href=\{prepHref\(\{ skill: move\.skill \}\)\}/)
})

test("a skill asked of a job that is not a room opens the target-role room on it", () => {
  const shell = read("components/preparations/prep-shell.tsx")
  assert.match(
    shell,
    /const selectedId = asked && !askedApp && !isRoleRoom\(asked\) && chosen\.skill && role \? ROLE_ROOM_ID : asked/,
  )
})
