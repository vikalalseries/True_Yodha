/**
 * L3: Tailor with Mentor has a phone entry on a tailored CV's hub (ADR-0028).
 */
import assert from "node:assert/strict"
import test from "node:test"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { renderToStaticMarkup } from "react-dom/server"

import type { CVStructured } from "../lib/api"
import type { OpenJobCv } from "../lib/cv/open-document"
import { MobileTailorMentor } from "../components/cv/mobile/mobile-tailor-mentor"
import { tailorLabel } from "../lib/cv/tailor-order"

const cv: CVStructured = {
  contact: { name: "Asha", title: "PM", email: "asha@example.com", phone: "", location: "", linkedin: "" },
  summary: "Product manager",
  skills_line: "SQL",
  education: [],
  achievements: [],
  experience: [{ company: "Acme", role: "PM", dates: "2023 – Present", location: "", bullets: ["Shipped onboarding"] }],
  projects: [],
  certs: [],
}

const job: OpenJobCv = {
  jobId: "job-1",
  company: "Zepto",
  title: "Product Manager",
  versionId: null,
  versionBelongsToJob: false,
  hiddenItems: [],
  sectionOrder: [],
  footerMarkHidden: false,
  save: async () => {},
  setItemsHidden: () => {},
  onTailored: () => {},
  mentorRequested: false,
  gapsRequested: null,
}

function render() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return renderToStaticMarkup(
    <QueryClientProvider client={client}>
      <MobileTailorMentor token="t" cv={cv} profile={null} allVersions={[]} job={job} />
    </QueryClientProvider>,
  )
}

test("a tailored CV's phone hub offers Tailor with Mentor and opens nothing by itself", () => {
  const html = render()

  assert.match(html, /Tailor with Mentor/)
  assert.match(html, /<button/)
  assert.doesNotMatch(html, /role="dialog"/)
})

test("the phone label matches the desktop header", () => {
  assert.equal(tailorLabel(false, 4), "Tailor with Mentor")
  assert.equal(tailorLabel(true, 1), "✓ Tailored · 1 section")
  assert.equal(tailorLabel(true, 4), "✓ Tailored · 4 sections")
})
