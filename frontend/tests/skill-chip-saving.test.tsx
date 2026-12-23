import assert from "node:assert/strict"
import test from "node:test"
import { renderToStaticMarkup } from "react-dom/server"

import { SkillProvenance } from "../components/cv/builder/skill-provenance"
import type { UserSkillItem } from "../lib/api"

const skill = { key: "sql", display_name: "SQL", level: 3, evidence_text: "" } as UserSkillItem

const render = (removed: boolean, saving: boolean) =>
  renderToStaticMarkup(
    <SkillProvenance
      allSkills={[skill]}
      removed={new Set(removed ? ["sql"] : [])}
      pendingKeys={new Set(saving ? ["sql"] : [])}
      onToggleRemoved={() => {}}
    />,
  )

test("a chip being removed reads as removed at once and is busy", () => {
  const html = render(false, true)
  assert.match(html, /is-removed is-saving/)
  assert.match(html, /aria-busy="true"/)
  assert.match(html, /aria-label="Restore SQL"/)
})

test("a chip being restored reads as restored at once", () => {
  const html = render(true, true)
  assert.doesNotMatch(html, /is-removed/)
  assert.match(html, /aria-label="Remove SQL"/)
})

test("it stays in the tab order while saving", () => {
  assert.doesNotMatch(render(false, true), / disabled/)
})
