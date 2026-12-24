import { describe, it } from "node:test"
import assert from "node:assert/strict"
import fs from "node:fs"
import path from "node:path"
import React from "react"
import { renderToStaticMarkup } from "react-dom/server"
import { PartnersDashboard, cityGroups } from "../components/partners/partners-dashboard"
import type { HiringPanelResponse, SkillDemand } from "../lib/api"
import { footerColumns, publicRouteSegments } from "../lib/site-routes"

const panel = {
  method: "sector-panel-v1",
  computed_at: "2026-12-23T20:50:00Z",
  sectors: [
    { sector: "Technology", live_roles: 3772, employers: 100 },
    { sector: "BFSI", live_roles: 27161, employers: 29 },
  ],
  coverage: { live_roles_tracked: 67873 },
} as unknown as HiringPanelResponse

const pune: SkillDemand = {
  city: "Pune",
  window: "all",
  computed_at: "2026-12-24T06:10:00Z",
  skills: [
    { skill: "Consulting", roles: 433, companies: 23 },
    { skill: "Python (Programming Language)", roles: 335, companies: 40 },
    { skill: "Automation", roles: 332, companies: 42 },
    { skill: "SQL (Programming Language)", roles: 320, companies: 37 },
  ],
}

const render = (p: HiringPanelResponse | null, c: SkillDemand[]) =>
  renderToStaticMarkup(React.createElement(PartnersDashboard, { panel: p, cities: c }))

describe("Partners dashboard (/partners)", () => {
  it("shows live totals, the largest sector first, and every download it links exists", () => {
    const html = render(panel, [pune])
    assert.ok(html.includes("67,873"))
    assert.ok(html.indexOf("BFSI") < html.indexOf("Technology"))
    const pdfs = [...html.matchAll(/href="(\/downloads\/[^"]+\.pdf)"/g)].map((m) => m[1])
    assert.equal(pdfs.length, 3)
    for (const pdf of pdfs) assert.ok(fs.statSync(path.join(process.cwd(), "public", pdf)).size > 50_000, pdf)
  })

  it("leaves out broad labels and the taxonomy's brackets", () => {
    assert.deepEqual(cityGroups([pune])[0].rows.map((row) => row.label), ["Python", "Automation", "SQL"])
  })

  it("keeps the page when a live read is missing, and never prints a zero for it", () => {
    const html = render(null, [])
    assert.ok(html.includes("26.0%"))
    assert.ok(!html.includes("Live openings by sector"))
    assert.ok(!html.includes("Skills in demand by city"))
  })

  it("tells a stranger nothing internal: no price, phone, user count, table or API name", () => {
    const html = render(panel, [pune])
    assert.ok(!/₹|tel:|\+91|_snapshot|partner\/v1|\bPV1\b|signups|forward-deployed/i.test(html))
  })

  it("is in the footer and the route registry", () => {
    const product = footerColumns().find((column) => column.title === "Product")
    assert.ok(product?.links.some((link) => link.href === "/partners"))
    assert.ok(publicRouteSegments().includes("partners"))
  })
})
