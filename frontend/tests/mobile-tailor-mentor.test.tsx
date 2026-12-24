/**
 * L3: Tailor with Mentor phone entry, one-main-button progression, hidden-item
 * preview honesty, and mobile export Apply handoff (ADR-0028).
 */
import assert from "node:assert/strict"
import test from "node:test"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { renderToStaticMarkup } from "react-dom/server"

import type { CVStructured } from "../lib/api"
import type { OpenJobCv } from "../lib/cv/open-document"
import { itemId } from "../lib/cv-compose"
import { MobileTailorMentor } from "../components/cv/mobile/mobile-tailor-mentor"
import { MobileDocumentPreview } from "../components/cv/mobile/mobile-document-preview"
import { MobileCVExportLayout } from "../components/cv/mobile/mobile-cv-export-layout"
import { mobileJobPrimaryStep } from "../components/cv/mobile/mobile-cv-model"
import { tailorLabel } from "../lib/cv/tailor-order"
import type { ApplyCapture } from "../components/jobs/use-apply-capture"

const cv: CVStructured = {
  contact: { name: "Asha", title: "PM", email: "asha@example.com", phone: "", location: "", linkedin: "" },
  summary: "Product manager",
  skills_line: "SQL",
  education: [],
  achievements: [],
  experience: [{
    company: "Acme",
    role: "PM",
    dates: "2023 – Present",
    location: "",
    bullets: ["Shipped onboarding", "Removed legacy funnel"],
  }],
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
  sourceUrl: "https://careers.zepto.example/pm",
  mentorRequested: false,
  gapsRequested: null,
}

function render(primary?: boolean, coverage?: { weak: number; gap: number }) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  if (coverage) client.setQueryData(["jd-coverage", job.jobId], {
    ...coverage, requirements: [], covered: 3, cached: true, computed_at: "2026-12-24",
  })
  return renderToStaticMarkup(
    <QueryClientProvider client={client}>
      <MobileTailorMentor token="t" cv={cv} profile={null} allVersions={[]} job={job} primary={primary} />
    </QueryClientProvider>,
  )
}

test("a tailored CV's phone hub offers Tailor with Mentor and opens nothing by itself", () => {
  const html = render()

  assert.match(html, /Tailor with Mentor/)
  assert.match(html, /<button/)
  assert.doesNotMatch(html, /role="dialog"/)
})

test("a job with no gaps does not read as Tailored until a tailored CV is accepted", () => {
  const html = render(undefined, { weak: 0, gap: 0 })

  assert.match(html, /Tailor with Mentor/)
  assert.doesNotMatch(html, /✓ Tailored/)
})

test("the phone label matches the desktop header", () => {
  assert.equal(tailorLabel(false, 4), "Tailor with Mentor")
  assert.equal(tailorLabel(true, 1), "✓ Tailored · 1 section")
  assert.equal(tailorLabel(true, 4), "✓ Tailored · 4 sections")
})

test("mobile job primary button progresses Tailor → Export → Apply", () => {
  assert.equal(mobileJobPrimaryStep({ tailored: false, downloaded: false, hasApplyUrl: true }), "tailor")
  assert.equal(mobileJobPrimaryStep({ tailored: true, downloaded: false, hasApplyUrl: true }), "export")
  assert.equal(mobileJobPrimaryStep({ tailored: true, downloaded: true, hasApplyUrl: true }), "apply")
  assert.equal(mobileJobPrimaryStep({ tailored: true, downloaded: true, hasApplyUrl: false }), "export")
})

test("MobileDocumentPreview omits hidden job items instead of showing a stale Main CV preview", () => {
  const hiddenBulletId = itemId("exp_bullet", 1, "Removed legacy funnel")
  const html = renderToStaticMarkup(
    <MobileDocumentPreview
      cv={cv}
      contact={{ name: "Asha", title: "PM", email: "asha@example.com", phone: "", location: "", linkedin: "" }}
      hidden={new Set([hiddenBulletId])}
      company="Zepto"
    />,
  )

  assert.match(html, /Shipped onboarding/)
  assert.doesNotMatch(html, /Removed legacy funnel/)
})

test("MobileCVExportLayout surfaces Apply beside download and shifts primary focus after download", () => {
  const capture: ApplyCapture = {
    target: {
      kind: "direct",
      url: "https://careers.zepto.example/pm",
      company: "Zepto",
      actionLabel: "Apply",
      destinationType: "direct_role",
    },
    href: "https://careers.zepto.example/pm",
    onApply: () => true,
    open: () => {},
    state: "idle",
    pending: false,
    answer: () => {},
    reportIssue: () => {},
    retry: () => {},
    jobId: "job-1",
    token: "t",
  }

  const beforeDownload = renderToStaticMarkup(
    <MobileCVExportLayout
      page={<div>Sheet</div>}
      template="classic"
      onTemplateChange={() => {}}
      checks={[]}
      passedCount={0}
      totalChecks={0}
      markHidden
      markBusy={false}
      canToggleMark={false}
      onToggleMark={() => {}}
      pdfBusy={false}
      docxBusy={false}
      docxError={null}
      downloaded={false}
      capture={capture}
      onDownloadPdf={() => {}}
      onDownloadDocx={() => {}}
      onBack={() => {}}
    />,
  )
  assert.match(beforeDownload, /bg-transparent[^>]*>↗ Apply<\/a>/)
  assert.match(beforeDownload, /bg-\[var\(--tm-interactive\)\][^>]*>.*?Download PDF<\/button>/)
  assert.match(beforeDownload, /https:\/\/careers\.zepto\.example\/pm/)

  const afterDownload = renderToStaticMarkup(
    <MobileCVExportLayout
      page={<div>Sheet</div>}
      template="classic"
      onTemplateChange={() => {}}
      checks={[]}
      passedCount={0}
      totalChecks={0}
      markHidden
      markBusy={false}
      canToggleMark={false}
      onToggleMark={() => {}}
      pdfBusy={false}
      docxBusy={false}
      docxError={null}
      downloaded
      capture={capture}
      onDownloadPdf={() => {}}
      onDownloadDocx={() => {}}
      onBack={() => {}}
    />,
  )
  assert.match(afterDownload, /bg-\[var\(--tm-interactive\)\][^>]*>↗ Apply<\/a>/)
  assert.match(afterDownload, /bg-transparent[^>]*>.*?Download PDF<\/button>/)
})
