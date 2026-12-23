import assert from "node:assert/strict"
import test from "node:test"
import {
  evaluateBundleBudgets,
  evaluateCvResilienceRun,
  evaluateLighthouseMetrics,
  resolveProfileRuns,
} from "../scripts/lighthouse-runner.mjs"

test("evaluateBundleBudgets passes when all core routes sit inside JS and CSS ceilings", () => {
  const measured = {
    "/": { jsKb: 306.7, cssKb: 18.7, chunks: 31 },
    "/preparations": { jsKb: 324.8, cssKb: 15.3, chunks: 27 },
  }
  const budgets = {
    "/": { maxJsKb: 345, maxCssKb: 30 },
    "/preparations": { maxJsKb: 360, maxCssKb: 28 },
  }
  const res = evaluateBundleBudgets(measured, budgets)
  assert.equal(res.ok, true)
  assert.deepEqual(res.violations, [])
})

test("evaluateBundleBudgets flags JS overage, CSS overage, and missing routes", () => {
  const measured = {
    "/": { jsKb: 390.2, cssKb: 18.7, chunks: 31 },
    "/preparations": { jsKb: 324.8, cssKb: 40.5, chunks: 27 },
  }
  const budgets = {
    "/": { maxJsKb: 345, maxCssKb: 30 },
    "/preparations": { maxJsKb: 360, maxCssKb: 28 },
    "/market": { maxJsKb: 415, maxCssKb: 45 },
  }
  const res = evaluateBundleBudgets(measured, budgets)
  assert.equal(res.ok, false)
  assert.equal(res.violations.length, 3)
  assert.match(res.violations[0], /\/: JS 390\.2 kB gz exceeds budget 345 kB gz/)
  assert.match(res.violations[1], /\/preparations: CSS 40\.5 kB gz exceeds budget 28 kB gz/)
  assert.match(res.violations[2], /\/market: missing/)
})

test("evaluateLighthouseMetrics enforces category scores and Core Web Vitals thresholds", () => {
  const budget = {
    performance: 0.8,
    accessibility: 0.95,
    bestPractices: 0.95,
    seo: 0.9,
    lcpMs: 2500,
    cls: 0.1,
    tbtMs: 200,
  }
  const healthyLhr = {
    categories: {
      performance: { score: 0.91 },
      accessibility: { score: 0.98 },
      "best-practices": { score: 1.0 },
      seo: { score: 0.95 },
    },
    audits: {
      "largest-contentful-paint": { numericValue: 1840 },
      "cumulative-layout-shift": { numericValue: 0.02 },
      "total-blocking-time": { numericValue: 80 },
    },
  }
  assert.equal(evaluateLighthouseMetrics(healthyLhr, budget).ok, true)

  const regressedLhr = {
    ...healthyLhr,
    categories: { ...healthyLhr.categories, performance: { score: 0.65 } },
    audits: {
      ...healthyLhr.audits,
      "largest-contentful-paint": { numericValue: 3200 },
      "cumulative-layout-shift": { numericValue: 0.19 },
    },
  }
  const fail = evaluateLighthouseMetrics(regressedLhr, budget, { checkSeo: false })
  assert.equal(fail.ok, false)
  assert.equal(fail.violations.length, 3)
  assert.match(fail.violations[0], /Performance: 65 < 80/)
  assert.match(fail.violations[1], /LCP: 3200ms > 2500ms/)
  assert.match(fail.violations[2], /CLS: 0\.19 > 0\.1/)
})

test("resolveProfileRuns expands --profile cv against baseUrl with authed non-SEO budgets", () => {
  const budgets = {
    cvLighthouse: {
      surfaces: [
        { name: "cv_library_mobile", path: "/cv", preset: "mobile", performance: 0.8, accessibility: 0.95, bestPractices: 0.95, lcpMs: 2500, cls: 0.1, tbtMs: 200 },
        { name: "cv_tailor_desktop", path: "/cv?jobId=R-QA-1", preset: "desktop", performance: 0.85, accessibility: 0.95, bestPractices: 0.95, lcpMs: 2200, cls: 0.1, tbtMs: 200 },
      ],
    },
  }
  const runs = resolveProfileRuns(budgets, { profile: "cv", baseUrl: "http://localhost:3000/" })
  assert.equal(runs.length, 2)
  assert.equal(runs[0].url, "http://localhost:3000/cv")
  assert.equal(runs[0].preset, "mobile")
  assert.equal(runs[0].checkSeo, false)
  assert.equal(runs[1].url, "http://localhost:3000/cv?jobId=R-QA-1")
  assert.equal(runs[1].budget.lcpMs, 2200)
})

test("resolveProfileRuns expands --profile market across public internships and /market lanes", () => {
  const budgets = {
    marketLighthouse: {
      surfaces: [
        { name: "internships_public_mobile", path: "/internships", preset: "mobile", checkSeo: true, performance: 0.85, accessibility: 0.95, bestPractices: 0.95, seo: 0.9, lcpMs: 2500, cls: 0.05, tbtMs: 200 },
        { name: "market_jobs_desktop", path: "/market", preset: "desktop", checkSeo: false, performance: 0.9, accessibility: 0.95, bestPractices: 0.95, lcpMs: 2000, cls: 0.05, tbtMs: 150 },
      ],
    },
  }
  const runs = resolveProfileRuns(budgets, { profile: "market", baseUrl: "http://localhost:3000/" })
  assert.equal(runs.length, 2)
  assert.equal(runs[0].url, "http://localhost:3000/internships")
  assert.equal(runs[0].checkSeo, true)
  assert.equal(runs[0].budget.seo, 0.9)
  assert.equal(runs[1].url, "http://localhost:3000/market")
  assert.equal(runs[1].checkSeo, false)
  assert.equal(runs[1].budget.lcpMs, 2000)
  assert.equal(runs[1].budget.cls, 0.05)
})

test("evaluateCvResilienceRun enforces all five degraded-CV invariants", () => {
  const budget = {
    maxVersionPolls: 20,
    maxTailPollsAfterTimeout: 0,
    maxPreparingPaintMs: 1500,
    layoutTimeoutMs: 45000,
    expectedTelemetryCount: 1,
    maxTransitionCls: 0.1,
  }
  const healthy = {
    preparingPaintMs: 420,
    preparingRoleStatus: true,
    workstationSkeletonVisible: false,
    totalVersionPolls: 18,
    tailPollsAfterTimeout: 0,
    stalledRoleAlert: true,
    uploadFreshCtaVisible: true,
    tryAgainCtaVisible: true,
    telemetryIssueCount: 1,
    transitionCls: 0.02,
  }
  const okRes = evaluateCvResilienceRun(healthy, budget)
  assert.equal(okRes.ok, true)
  assert.deepEqual(okRes.violations, [])

  const broken = evaluateCvResilienceRun(
    {
      preparingPaintMs: 2100,
      preparingRoleStatus: false,
      workstationSkeletonVisible: true,
      totalVersionPolls: 102,
      tailPollsAfterTimeout: 14,
      stalledRoleAlert: false,
      uploadFreshCtaVisible: false,
      tryAgainCtaVisible: true,
      telemetryIssueCount: 0,
      transitionCls: 0.24,
    },
    budget,
  )
  assert.equal(broken.ok, false)
  assert.ok(broken.violations.some((v) => /Preparing status paint/.test(v)))
  assert.ok(broken.violations.some((v) => /silent workstation skeleton/.test(v)))
  assert.ok(broken.violations.some((v) => /GET \/cv\/versions polls: 102 > 20/.test(v)))
  assert.ok(broken.violations.some((v) => /Polls after timeout: 14 > 0/.test(v)))
  assert.ok(broken.violations.some((v) => /Stalled recovery door/.test(v)))
  assert.ok(broken.violations.some((v) => /cv-interface-issue beacons: 0 !== 1/.test(v)))
  assert.ok(broken.violations.some((v) => /Transition CLS: 0\.24 > 0\.1/.test(v)))
})
