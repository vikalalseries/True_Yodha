/**
 * UX-23. `total` counts every listing Myro holds, live or not, so it may only be
 * captioned "Listings tracked". "Verified live" is claimed only once 100 or more
 * were opened inside the window; a handful (13 of 79,183 on 2026-12-21) is hidden
 * instead of printed beside the pool.
 */
import assert from "node:assert/strict"
import test from "node:test"

import { renderToStaticMarkup } from "react-dom/server"

import { ProvenanceBody } from "../components/mission-control/peek-surfaces"
import type { JobProvenance } from "../lib/api"

const pool = (over: Partial<JobProvenance> = {}): JobProvenance => ({
  total: 79183, agent: 79180, community: 3, verified_live: 13, verified_window_days: 7, mine: 0, ...over,
})

test("a handful of re-checks is hidden and the pool is called what it is", () => {
  const html = renderToStaticMarkup(<ProvenanceBody data={pool()} />)
  assert.match(html, /79,183/)
  assert.match(html, /Listings tracked/)
  assert.doesNotMatch(html, /Verified live/)
  assert.doesNotMatch(html, /Live tracked/)
  assert.doesNotMatch(html, />13</)
  assert.doesNotMatch(html, /of 79,183 tracked/)
})

test("enough re-checks to defend the claim makes verified live the hero", () => {
  const html = renderToStaticMarkup(<ProvenanceBody data={pool({ verified_live: 1200 })} />)
  assert.match(html, /1,200/)
  assert.match(html, /Verified live · 7d/)
  assert.match(html, /of 79,183 tracked/)
  assert.doesNotMatch(html, /Listings tracked/)
})

test("exactly 100 is enough, 99 is not", () => {
  assert.match(renderToStaticMarkup(<ProvenanceBody data={pool({ verified_live: 100 })} />), /Verified live/)
  assert.doesNotMatch(renderToStaticMarkup(<ProvenanceBody data={pool({ verified_live: 99 })} />), /Verified live/)
})

test("the source split and the person's own additions still show", () => {
  const html = renderToStaticMarkup(<ProvenanceBody data={pool({ mine: 4 })} />)
  assert.match(html, /Myro agent <b>79,180<\/b>/)
  assert.match(html, /People like you <b>3<\/b>/)
  assert.match(html, /You added <b>4<\/b>/)
})
