import assert from "node:assert/strict"
import test from "node:test"
import { renderToStaticMarkup } from "react-dom/server"

import { WeeklyGoalBody } from "../components/mission-control/peek-surfaces"

const noop = () => {}

test("WeeklyGoalBody offers 3, 5, and 10 when no goal is set and never invents a goal", () => {
  const html = renderToStaticMarkup(
    <WeeklyGoalBody
      data={{ goal: null, done: 0, week_start: "2026-12-21" }}
      editing={false}
      savingTarget={null}
      error={null}
      onPick={noop}
      onToggleEdit={noop}
    />,
  )
  assert.match(html, /3 \/ wk/)
  assert.match(html, /5 \/ wk/)
  assert.match(html, /10 \/ wk/)
  assert.doesNotMatch(html, /Weekly goal \d+ of \d+/)
  assert.doesNotMatch(html, /Clear/)
})

test("WeeklyGoalBody shows Weekly goal 2 of 5 with progress bar when set", () => {
  const html = renderToStaticMarkup(
    <WeeklyGoalBody
      data={{ goal: 5, done: 2, week_start: "2026-12-21" }}
      editing={false}
      savingTarget={null}
      error={null}
      onPick={noop}
      onToggleEdit={noop}
    />,
  )
  assert.match(html, /Weekly goal 2 of 5/)
  assert.match(html, /width:40%/)
  assert.match(html, /Change/)
})

test("WeeklyGoalBody caps progress at 100% and highlights with tm-success when goal is met", () => {
  const html = renderToStaticMarkup(
    <WeeklyGoalBody
      data={{ goal: 3, done: 5, week_start: "2026-12-21" }}
      editing={false}
      savingTarget={null}
      error={null}
      onPick={noop}
      onToggleEdit={noop}
    />,
  )
  assert.match(html, /Weekly goal 5 of 3/)
  assert.match(html, /width:100%/)
  assert.match(html, /var\(--tm-success\)/)
})

test("WeeklyGoalBody offers Clear and Cancel while editing an existing goal", () => {
  const html = renderToStaticMarkup(
    <WeeklyGoalBody
      data={{ goal: 5, done: 2, week_start: "2026-12-21" }}
      editing={true}
      savingTarget={null}
      error={null}
      onPick={noop}
      onToggleEdit={noop}
    />,
  )
  assert.match(html, /3 \/ wk/)
  assert.match(html, /5 \/ wk/)
  assert.match(html, /10 \/ wk/)
  assert.match(html, /Clear/)
  assert.match(html, /Cancel/)
})
