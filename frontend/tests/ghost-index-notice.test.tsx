/**
 * Withdrawal contract (2026-12-24, marketing/OUTREACH.md §2C):
 *
 * - /ghost-index and /ghost-index/method stay live as dated withdrawal notices
 *   with zero rates, zero employer names, and clear paths to live hiring data.
 * - Ghost Job Index leaves footer, sitemap, and authed navigation while
 *   closed-role verification is rebuilt.
 * - Published October newsletter issues (#22 and #23) carry the dated
 *   correction note and no withdrawn employer-rate tables, datasets, or FAQs.
 */
import assert from "node:assert/strict"
import test from "node:test"
import { renderToStaticMarkup } from "react-dom/server"

import {
  GhostIndexMethodArchive,
  GhostIndexWithdrawal,
} from "../components/ghost-index/ghost-index-withdrawal"
import { LegitimacyBadge } from "../components/jobs/match-brain"
import { CONTENT_NAV } from "../lib/nav-items"
import { getIssueBySlug } from "../lib/newsletter"
import { footerColumns, publicRouteSegments, sitemapStaticEntries } from "../lib/site-routes"

const EMPLOYER_NAMES = /CRISIL|Citibank|Wells Fargo|AB InBev|Palo Alto|Okta|Barclays|Capgemini/i

test("/ghost-index renders a dated withdrawal notice with no rates or employer names", () => {
  const html = renderToStaticMarkup(<GhostIndexWithdrawal />)
  assert.match(html, /24 December 2026/)
  assert.match(html, /withdrawn/i)
  assert.match(html, /href="\/hiring"/)
  assert.match(html, /href="\/ghost-index\/method"/)
  assert.doesNotMatch(html, /\d+%/)
  assert.doesNotMatch(html, EMPLOYER_NAMES)
})

test("/ghost-index/method renders the archived v2 method with the withdrawal notice", () => {
  const html = renderToStaticMarkup(<GhostIndexMethodArchive />)
  assert.match(html, /24 December 2026/)
  assert.match(html, /withdrawn/i)
  assert.match(html, /href="\/ghost-index"/)
  assert.match(html, /href="\/hiring"/)
  assert.doesNotMatch(html, /\d+%/)
  assert.doesNotMatch(html, EMPLOYER_NAMES)
})

test("Ghost Job Index stays registered as a live route but leaves footer, sitemap and nav", () => {
  assert.ok(publicRouteSegments().includes("ghost-index"))
  const footerHrefs = footerColumns().flatMap((c) => c.links.map((l) => l.href))
  assert.ok(!footerHrefs.includes("/ghost-index"))
  const sitemapUrls = sitemapStaticEntries("https://www.himyro.com").map((e) => e.url)
  assert.ok(!sitemapUrls.some((u) => u.includes("/ghost-index")))
  assert.ok(!CONTENT_NAV.some((item) => item.href === "/ghost-index"))
})

test("LegitimacyBadge flags suspicious JDs without claiming ghost job", () => {
  const html = renderToStaticMarkup(<LegitimacyBadge tier="suspicious" reason="asks for fee" />)
  assert.match(html, /Verify before applying/)
  assert.doesNotMatch(html, /ghost job/i)
})

test("Newsletter issues #22 and #23 carry the dated correction and zero withdrawn rates", async () => {
  for (const slug of [
    "2026-10-ghost-job-index-mnc-employers",
    "2026-10-open-role-apply-on-their-page",
  ]) {
    const issue = await getIssueBySlug(slug)
    assert.ok(issue, `${slug} must remain published`)
    assert.equal(issue.dataset, undefined, `${slug} must not emit a withdrawn dataset CSV/JSON-LD`)
    assert.equal(issue.ogImage, undefined, `${slug} must not reference a withdrawn OG chart`)
    assert.match(issue.summary, /24 December 2026/)
    assert.match(issue.content, /Correction \(24 December 2026\)/)
    assert.doesNotMatch(issue.summary, /\d+%/)
    assert.doesNotMatch(issue.content, /\d+%/)
    for (const faq of issue.faqs ?? []) {
      assert.doesNotMatch(faq.a, /\d+%/)
    }
  }
})
