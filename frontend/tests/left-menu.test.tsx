/** The desktop left menu (#80), through its interface (ADR-0028). */
import assert from "node:assert/strict"
import test from "node:test"
import { renderToStaticMarkup } from "react-dom/server"

import type { ApplicationResponse, LadderRoom } from "../lib/api"
import {
  LeftMenuCompanies,
  LeftMenuNextPrep,
  LeftMenuSkills,
  nextPrep,
  topSkills,
} from "../components/shell/left-menu"

const app = (job_id: string, status: string, interview_on: string | null = null) =>
  ({ job_id, status, interview_on, title: `Role ${job_id}`, company: "Acme" }) as ApplicationResponse
const room = (job_id: string, steps: number[]) => ({ job_id, steps }) as LadderRoom
const skill = (key: string, level: number) => ({
  key, level, display_name: key, proficiency_title: "", evidence_text: null,
})

test("the next room is the nearest interview with a step still open", () => {
  const apps = [app("a", "applied"), app("b", "interviewing", "2026-12-30"), app("c", "saved")]
  const rooms = [room("a", [2, 0, 0, 0]), room("b", [2, 2, 1, 0]), room("c", [0, 0, 0, 0])]

  assert.deepEqual(nextPrep(apps, rooms, new Date(2026, 11, 24)), {
    jobId: "b", title: "Role b", company: "Acme", step: 3,
  })
})

test("saved jobs and finished rooms are not next up", () => {
  const apps = [app("a", "applied"), app("c", "saved")]
  const rooms = [room("a", [2, 2, 2, 2]), room("c", [0, 0, 0, 0])]

  assert.equal(nextPrep(apps, rooms, new Date(2026, 11, 24)), null)
})

test("skills show their level, highest first, once each", () => {
  const skills = topSkills({
    by_domain: {},
    by_cluster: { one: [skill("SQL", 2), skill("Python", 4)], two: [skill("SQL", 2)] },
  })
  const html = renderToStaticMarkup(<LeftMenuSkills skills={skills} />)

  assert.match(html, /Python[\s\S]*L4[\s\S]*SQL[\s\S]*L2/)
  assert.equal(html.match(/SQL/g)?.length, 1)
})

test("a block with nothing to say draws nothing", () => {
  assert.equal(renderToStaticMarkup(<LeftMenuSkills skills={[]} />), "")
  assert.equal(renderToStaticMarkup(<LeftMenuCompanies names={[]} />), "")
  assert.equal(renderToStaticMarkup(<LeftMenuNextPrep next={null} />), "")
})

test("followed companies and the next room are links", () => {
  assert.match(renderToStaticMarkup(<LeftMenuCompanies names={["Acme Pay"]} />), /href="\/companies\/Acme%20Pay"/)
  const html = renderToStaticMarkup(
    <LeftMenuNextPrep next={{ jobId: "7", title: "Analyst", company: "Acme", step: 2 }} />,
  )
  assert.match(html, /href="\/preparations/)
  assert.match(html, /Step 2 of 4/)
})
