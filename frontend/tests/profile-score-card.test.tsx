/**
 * UX-04: /me on a phone showed score 0 and "0 sessions" until the bootstrap read
 * landed, then jumped to the real figures. Until then the figures are skeletons.
 */
import assert from "node:assert/strict"
import test from "node:test"

import { renderToStaticMarkup } from "react-dom/server"

import { ProfileScoreCard } from "../mobile/redesign/profile-surface"

const card = (loading: boolean) =>
  renderToStaticMarkup(
    <ProfileScoreCard
      loading={loading} score={12.8} tierLabel="Emerging" toNext="7.2 points to Rising"
      sessions={2} streak={0} coins={30} ringOn
    />,
  )

test("while the read is pending no figure is claimed", () => {
  const html = card(true)
  assert.doesNotMatch(html, />12\.8</)
  assert.doesNotMatch(html, />2</)
  assert.doesNotMatch(html, /Emerging/)
  assert.doesNotMatch(html, /points to/)
  assert.match(html, /Myro Score loading/)
})

test("once the read lands the figures show", () => {
  const html = card(false)
  assert.match(html, />12\.8</)
  assert.match(html, />2<\/b> sessions/)
  assert.match(html, /Emerging/)
  assert.match(html, /7\.2 points to Rising/)
  assert.match(html, /Myro Score 12\.8/)
})
