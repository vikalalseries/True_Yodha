import assert from "node:assert/strict"
import test from "node:test"
import { renderToStaticMarkup } from "react-dom/server"

import { WeaveExtrasCard } from "../components/cv/builder/weave-extras-card"
import { diffSkillLines } from "../lib/cv/word-diff"

const changed = (items: { text: string; changed: boolean }[]) => items.filter(i => i.changed).map(i => i.text)

test("marks whole skills, not words", () => {
  const lines = diffSkillLines("Python, Prompt Engineering, HTML", "Python, Prompt Design, LLMs")
  assert.deepEqual(changed(lines.before), ["Prompt Engineering", "HTML"])
  assert.deepEqual(changed(lines.after), ["Prompt Design", "LLMs"])
})

test("a reordered or recased skill is not a change", () => {
  const lines = diffSkillLines("SQL | Python", "python, sql")
  assert.deepEqual(changed([...lines.before, ...lines.after]), [])
})

test("commas inside brackets stay with their skill", () => {
  assert.equal(diffSkillLines("AWS (S3, EC2), SQL", "SQL").before[0].text, "AWS (S3, EC2)")
})

test("the card shows the old line and the new line each whole", () => {
  const html = renderToStaticMarkup(
    <WeaveExtrasCard
      summary={null}
      skillsLine="Python, LLMs"
      currentSummary=""
      currentSkillsLine="Python, HTML"
    />,
  )
  assert.match(html, /Yours<\/span>.*Python.*<del class="cvb-diff-del">HTML<\/del>.*New<\/span>/)
  assert.match(html, /New<\/span>.*Python.*<ins class="cvb-diff-ins">LLMs<\/ins>/)
})
