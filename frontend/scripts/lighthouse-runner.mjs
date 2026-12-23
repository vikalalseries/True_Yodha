#!/usr/bin/env node
/**
 * Myro Frontend Performance & Lighthouse Runner (spec #77 C4).
 *
 * Two modes behind one budget contract (`frontend/perf-budgets.json`):
 *   1. `--mode bundle` (`npm run check:perf-budget`):
 *      Deterministic CI gate over `.next/app-build-manifest.json` +
 *      `.next/app-path-routes-manifest.json`. Measures exact gzipped JS & CSS
 *      transfer size per core-loop route in <100ms with zero network calls.
 *   2. `--mode lighthouse --url <url> [--preset mobile|desktop] [--public]`
 *      (`npm run perf:lighthouse`):
 *      Runs Lighthouse CLI in headless Chrome, saves full JSON report to
 *      `frontend/.perf-reports/`, and enforces category + CWV budgets.
 */

import { execFileSync } from "node:child_process"
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs"
import { dirname, join, resolve } from "node:path"
import { fileURLToPath } from "node:url"
import { gzipSync } from "node:zlib"

const __dirname = dirname(fileURLToPath(import.meta.url))
const FRONTEND_DIR = resolve(__dirname, "..")
const DEFAULT_BUDGETS_PATH = join(FRONTEND_DIR, "perf-budgets.json")

/** Measure exact gzipped JS & CSS transfer sizes (in kB) for every App Router route. */
export function measureNextBundle(nextDir) {
  const appManifestPath = join(nextDir, "app-build-manifest.json")
  const routesManifestPath = join(nextDir, "app-path-routes-manifest.json")
  if (!existsSync(appManifestPath) || !existsSync(routesManifestPath)) {
    throw new Error(`Missing Next.js build manifests in ${nextDir}. Run "npm run build" first.`)
  }
  const appManifest = JSON.parse(readFileSync(appManifestPath, "utf8"))
  const pathRoutes = JSON.parse(readFileSync(routesManifestPath, "utf8"))

  const gzCache = new Map()
  const gzipBytes = (relPath) => {
    if (gzCache.has(relPath)) return gzCache.get(relPath)
    const full = join(nextDir, relPath)
    const size = existsSync(full) ? gzipSync(readFileSync(full)).length : 0
    gzCache.set(relPath, size)
    return size
  }

  /** @type {Record<string, { jsKb: number; cssKb: number; chunks: number }>} */
  const measured = {}
  for (const [appPath, route] of Object.entries(pathRoutes)) {
    const files = appManifest.pages?.[appPath]
    if (!Array.isArray(files)) continue
    let jsBytes = 0
    let cssBytes = 0
    const unique = new Set(files)
    for (const rel of unique) {
      if (rel.endsWith(".js")) jsBytes += gzipBytes(rel)
      else if (rel.endsWith(".css")) cssBytes += gzipBytes(rel)
    }
    measured[route] = {
      jsKb: Math.round((jsBytes / 1024) * 10) / 10,
      cssKb: Math.round((cssBytes / 1024) * 10) / 10,
      chunks: unique.size,
    }
  }
  return measured
}

/** Compare measured route bundle weights against `perf-budgets.json` ceilings. */
export function evaluateBundleBudgets(measured, budgets) {
  const rows = []
  const violations = []
  for (const [route, limit] of Object.entries(budgets)) {
    const actual = measured[route]
    if (!actual) {
      violations.push(`${route}: missing from .next/app-path-routes-manifest.json`)
      rows.push({ route, jsKb: null, maxJsKb: limit.maxJsKb, cssKb: null, maxCssKb: limit.maxCssKb, ok: false })
      continue
    }
    const jsOver = actual.jsKb > limit.maxJsKb
    const cssOver = actual.cssKb > limit.maxCssKb
    if (jsOver) {
      violations.push(`${route}: JS ${actual.jsKb} kB gz exceeds budget ${limit.maxJsKb} kB gz`)
    }
    if (cssOver) {
      violations.push(`${route}: CSS ${actual.cssKb} kB gz exceeds budget ${limit.maxCssKb} kB gz`)
    }
    rows.push({
      route,
      jsKb: actual.jsKb,
      maxJsKb: limit.maxJsKb,
      cssKb: actual.cssKb,
      maxCssKb: limit.maxCssKb,
      ok: !jsOver && !cssOver,
    })
  }
  return { ok: violations.length === 0, rows, violations }
}

/** Evaluate a Lighthouse JSON report (LHR) against category & Core Web Vitals budgets. */
export function evaluateLighthouseMetrics(lhr, budget, { checkSeo = true } = {}) {
  const categories = lhr?.categories ?? {}
  const audits = lhr?.audits ?? {}

  const metrics = {
    performance: categories.performance?.score ?? null,
    accessibility: categories.accessibility?.score ?? null,
    bestPractices: categories["best-practices"]?.score ?? null,
    seo: categories.seo?.score ?? null,
    lcpMs: audits["largest-contentful-paint"]?.numericValue ?? null,
    cls: audits["cumulative-layout-shift"]?.numericValue ?? null,
    tbtMs: audits["total-blocking-time"]?.numericValue ?? null,
  }

  const violations = []
  const checkMin = (key, label) => {
    if (budget[key] == null) return
    const val = metrics[key]
    if (val == null || val < budget[key]) {
      violations.push(`${label}: ${val == null ? "missing" : Math.round(val * 100)} < ${Math.round(budget[key] * 100)}`)
    }
  }
  const checkMax = (key, label, unit) => {
    if (budget[key] == null) return
    const val = metrics[key]
    if (val == null || val > budget[key]) {
      violations.push(`${label}: ${val == null ? "missing" : Math.round(val * 1000) / 1000}${unit} > ${budget[key]}${unit}`)
    }
  }

  checkMin("performance", "Performance")
  checkMin("accessibility", "Accessibility")
  checkMin("bestPractices", "Best Practices")
  if (checkSeo) checkMin("seo", "SEO")
  checkMax("lcpMs", "LCP", "ms")
  checkMax("cls", "CLS", "")
  checkMax("tbtMs", "TBT", "ms")

  return { ok: violations.length === 0, metrics, violations }
}

/** Expand a named Lighthouse profile (e.g. `--profile cv` or `--profile market`) against `baseUrl`. */
export function resolveProfileRuns(budgets, { profile, baseUrl }) {
  const sectionKey = profile === "cv" ? "cvLighthouse" : profile === "market" ? "marketLighthouse" : null
  if (!sectionKey) {
    throw new Error(`Unknown Lighthouse profile "${profile}". Supported: cv, cv-resilience, market.`)
  }
  const cleanBase = String(baseUrl || "").replace(/\/+$/, "")
  if (!cleanBase) {
    throw new Error(`--profile ${profile} requires --url <baseUrl> (e.g. http://localhost:3000)`)
  }
  const surfaces = budgets?.[sectionKey]?.surfaces ?? []
  return surfaces.map((s) => ({
    name: s.name,
    url: `${cleanBase}${s.path.startsWith("/") ? s.path : `/${s.path}`}`,
    preset: s.preset,
    checkSeo: Boolean(s.checkSeo),
    budget: {
      performance: s.performance,
      accessibility: s.accessibility,
      bestPractices: s.bestPractices,
      ...(s.seo != null ? { seo: s.seo } : {}),
      lcpMs: s.lcpMs,
      cls: s.cls,
      tbtMs: s.tbtMs,
    },
  }))
}

/**
 * Pure evaluator for `--profile cv-resilience` (Spec #78 §3.3).
 * Checks all five degraded-CV invariants on a contact-only / empty-structured
 * baseline fixture:
 *   1. Honest preparing status within budget (no silent workstation skeleton)
 *   2. Bounded GET /cv/versions polling ceiling + zero tail polls past timeout
 *   3. Stalled recovery door (`role="alert"`, Upload fresh CV + Try again CTAs)
 *   4. Exact-once operator telemetry (`POST /v1/telemetry/cv-interface-issue`)
 *   5. Layout stability (`CLS <= maxTransitionCls`) across recovery transition
 */
export function evaluateCvResilienceRun(observation, budget) {
  const violations = []

  if (!observation.preparingRoleStatus || observation.preparingPaintMs == null || observation.preparingPaintMs > budget.maxPreparingPaintMs) {
    violations.push(
      `Preparing status paint: role="status"=${Boolean(observation.preparingRoleStatus)} ` +
      `at ${observation.preparingPaintMs ?? "missing"}ms (budget <= ${budget.maxPreparingPaintMs}ms)`,
    )
  }
  if (observation.workstationSkeletonVisible) {
    violations.push("Zero silent skeleton trap: silent workstation skeleton remained visible over missing cv_structured")
  }
  if (observation.totalVersionPolls == null || observation.totalVersionPolls > budget.maxVersionPolls) {
    violations.push(`GET /cv/versions polls: ${observation.totalVersionPolls ?? "missing"} > ${budget.maxVersionPolls}`)
  }
  const maxTail = budget.maxTailPollsAfterTimeout ?? 0
  if (observation.tailPollsAfterTimeout == null || observation.tailPollsAfterTimeout > maxTail) {
    violations.push(`Polls after timeout: ${observation.tailPollsAfterTimeout ?? "missing"} > ${maxTail}`)
  }
  if (!observation.stalledRoleAlert || !observation.uploadFreshCtaVisible || !observation.tryAgainCtaVisible) {
    violations.push(
      `Stalled recovery door incomplete: alert=${Boolean(observation.stalledRoleAlert)} ` +
      `uploadCta=${Boolean(observation.uploadFreshCtaVisible)} tryAgainCta=${Boolean(observation.tryAgainCtaVisible)}`,
    )
  }
  if (observation.telemetryIssueCount !== budget.expectedTelemetryCount) {
    violations.push(
      `cv-interface-issue beacons: ${observation.telemetryIssueCount ?? "missing"} !== ${budget.expectedTelemetryCount}`,
    )
  }
  if (observation.transitionCls == null || observation.transitionCls > budget.maxTransitionCls) {
    violations.push(`Transition CLS: ${observation.transitionCls ?? "missing"} > ${budget.maxTransitionCls}`)
  }

  return { ok: violations.length === 0, observation, violations }
}

function parseArgs(argv) {
  const out = { mode: "bundle", url: "", preset: "mobile", profile: "", isPublic: false }
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i]
    if (arg === "--mode" && argv[i + 1]) out.mode = argv[++i]
    else if (arg === "--url" && argv[i + 1]) out.url = argv[++i]
    else if (arg === "--preset" && argv[i + 1]) out.preset = argv[++i]
    else if (arg === "--profile" && argv[i + 1]) out.profile = argv[++i]
    else if (arg === "--public") out.isPublic = true
  }
  return out
}

function runBundleCheck(budgets) {
  const measured = measureNextBundle(join(FRONTEND_DIR, ".next"))
  const result = evaluateBundleBudgets(measured, budgets.bundleBudgets)
  console.log("Frontend performance bundle budgets (gzipped):")
  for (const row of result.rows) {
    const mark = row.ok ? "✓" : "✗"
    const js = row.jsKb == null ? "missing" : `${row.jsKb}kB / ${row.maxJsKb}kB`
    const css = row.cssKb == null ? "missing" : `${row.cssKb}kB / ${row.maxCssKb}kB`
    console.log(`  ${mark} ${row.route.padEnd(24)} JS ${js.padEnd(18)} CSS ${css}`)
  }
  if (!result.ok) {
    console.error("\nBundle budget violations:")
    for (const v of result.violations) console.error(`  - ${v}`)
    process.exit(1)
  }
  console.log("\n✓ All core-loop route bundle budgets green.")
}

function runSingleLighthouse({ url, preset, budget, checkSeo, name }) {
  const reportsDir = join(FRONTEND_DIR, ".perf-reports")
  mkdirSync(reportsDir, { recursive: true })
  const slug = (name || url).replace(/[^a-z0-9]+/gi, "-").replace(/^-|-$/g, "").slice(0, 48)
  const reportPath = join(reportsDir, `lh-${preset}-${slug}.json`)

  const lhArgs = [
    "--yes",
    "lighthouse",
    url,
    "--output=json",
    `--output-path=${reportPath}`,
    "--quiet",
    "--no-enable-error-reporting",
    "--chrome-flags=--headless --no-sandbox --disable-gpu",
    ...(preset === "desktop" ? ["--preset=desktop"] : []),
  ]
  execFileSync("npx", lhArgs, { stdio: "inherit" })
  const lhr = JSON.parse(readFileSync(reportPath, "utf8"))
  const result = evaluateLighthouseMetrics(lhr, budget, { checkSeo })
  const summaryPath = join(reportsDir, `lh-${preset}-${slug}.summary.json`)
  writeFileSync(summaryPath, JSON.stringify({ name: name ?? null, url, preset, ...result }, null, 2))

  console.log(`\nLighthouse (${preset}${name ? ` · ${name}` : ""}) — ${url}`)
  console.log(
    `  Perf=${Math.round((result.metrics.performance ?? 0) * 100)} ` +
    `A11y=${Math.round((result.metrics.accessibility ?? 0) * 100)} ` +
    `BP=${Math.round((result.metrics.bestPractices ?? 0) * 100)} ` +
    `SEO=${Math.round((result.metrics.seo ?? 0) * 100)} | ` +
    `LCP=${Math.round(result.metrics.lcpMs ?? 0)}ms ` +
    `CLS=${(result.metrics.cls ?? 0).toFixed(3)} ` +
    `TBT=${Math.round(result.metrics.tbtMs ?? 0)}ms`,
  )
  return result
}

function runCvResilienceAudit(budgets, { url }) {
  const cleanBase = String(url || "").replace(/\/+$/, "")
  if (!cleanBase) {
    console.error("Usage: npm run perf:lighthouse -- --profile cv-resilience --url http://localhost:3000")
    process.exit(2)
  }
  const budget = budgets.cvResilience
  if (!budget) {
    console.error("Missing cvResilience section in perf-budgets.json")
    process.exit(2)
  }
  const pyBin = join(FRONTEND_DIR, "..", "backend", ".venv", "bin", "python")
  const py = existsSync(pyBin) ? pyBin : "python3"
  const probeScript = [
    "import json, sys, time",
    "from playwright.sync_api import sync_playwright",
    "base = sys.argv[1]",
    "timeout_ms = int(sys.argv[2])",
    "polls = []",
    "beacons = []",
    "with sync_playwright() as p:",
    "    browser = p.chromium.launch(headless=True)",
    "    ctx = browser.new_context(viewport={'width': 1280, 'height': 800})",
    "    page = ctx.new_page()",
    "    page.add_init_script('''",
    "      window.__cls = 0;",
    "      new PerformanceObserver((list) => {",
    "        for (const e of list.getEntries()) { if (!e.hadRecentInput) window.__cls += e.value; }",
    "      }).observe({ type: 'layout-shift', buffered: true });",
    "      const origSetTimeout = window.setTimeout.bind(window);",
    "      const origSetInterval = window.setInterval.bind(window);",
    "      const origNow = Date.now.bind(Date);",
    "      const t0 = origNow();",
    "      const SCALE = 25;",
    "      Date.now = () => t0 + (origNow() - t0) * SCALE;",
    "      window.setTimeout = (fn, ms = 0, ...a) => origSetTimeout(fn, Math.max(4, Number(ms) / SCALE), ...a);",
    "      window.setInterval = (fn, ms = 0, ...a) => origSetInterval(fn, Math.max(4, Number(ms) / SCALE), ...a);",
    "    ''')",
    "    def on_versions(route):",
    "        polls.append(time.monotonic())",
    "        route.fulfill(status=200, content_type='application/json', body=json.dumps({",
    "            'versions': [{",
    "                'id': 5, 'user_version_number': 1, 'kind': 'baseline_upload', 'job_id': None,",
    "                'parent_version_id': None, 'baseline_version_id': None, 'title': 'Uploaded baseline CV',",
    "                'hidden_items': [], 'edited_items': {},",
    "                'cv_structured': {'contact': {'name': 'QA', 'title': '', 'email': '', 'phone': '', 'location': '', 'linkedin': ''}},",
    "                'body_text': 'QA CANDIDATE — Product Manager with 5 years experience.',",
    "                'polished_text': None, 'ai_polished': False, 'created_at': '2026-04-26T07:41:59Z',",
    "                'job_title': None, 'company_name': None, 'footer_mark_hidden': False,",
    "            }]",
    "        }))",
    "    page.route('**/cv/versions*', on_versions)",
    "    page.route('**/v1/telemetry/cv-interface-issue*', lambda r: (beacons.append(1), r.fulfill(status=202, content_type='application/json', body='{\"ok\":true}')))",
    "    t_nav = time.monotonic()",
    "    page.goto(f'{base}/cv?jobId=R-QA-1', wait_until='domcontentloaded')",
    "    page.locator('[role=\"status\"]').first.wait_for(state='visible', timeout=4000)",
    "    prep_ms = round((time.monotonic() - t_nav) * 1000)",
    "    skel = page.locator('[data-testid=\"cv-workstation-skeleton\"]').is_visible()",
    "    page.locator('[role=\"alert\"]').first.wait_for(state='visible', timeout=6000)",
    "    polls_at_timeout = len(polls)",
    "    page.wait_for_timeout(600)",
    "    tail_polls = len(polls) - polls_at_timeout",
    "    upload_cta = page.get_by_role('button', name='Upload fresh CV').is_visible()",
    "    retry_cta = page.get_by_role('button', name='Try loading again').is_visible()",
    "    cls_val = round(float(page.evaluate('window.__cls || 0')), 4)",
    "    browser.close()",
    "print(json.dumps({",
    "    'preparingPaintMs': prep_ms, 'preparingRoleStatus': True, 'workstationSkeletonVisible': skel,",
    "    'totalVersionPolls': polls_at_timeout, 'tailPollsAfterTimeout': tail_polls,",
    "    'stalledRoleAlert': True, 'uploadFreshCtaVisible': upload_cta, 'tryAgainCtaVisible': retry_cta,",
    "    'telemetryIssueCount': len(beacons), 'transitionCls': cls_val,",
    "}))",
  ].join("\n")

  const stdout = execFileSync(py, ["-c", probeScript, cleanBase, String(budget.layoutTimeoutMs)], {
    encoding: "utf8",
  })
  const observation = JSON.parse(stdout.trim().split("\n").pop())
  const result = evaluateCvResilienceRun(observation, budget)
  const reportsDir = join(FRONTEND_DIR, ".perf-reports")
  mkdirSync(reportsDir, { recursive: true })
  writeFileSync(join(reportsDir, "cv-resilience.summary.json"), JSON.stringify({ url: cleanBase, ...result }, null, 2))

  console.log(`\nCV Resilience Audit — ${cleanBase}/cv?jobId=R-QA-1`)
  console.log(
    `  prep=${observation.preparingPaintMs}ms polls=${observation.totalVersionPolls} ` +
    `tailPolls=${observation.tailPollsAfterTimeout} beacons=${observation.telemetryIssueCount} ` +
    `CLS=${observation.transitionCls}`,
  )
  if (!result.ok) {
    console.error("CV resilience budget violations:")
    for (const v of result.violations) console.error(`  - ${v}`)
    process.exit(1)
  }
  console.log("✓ CV resilience budgets passed.")
}

function runLighthouseAudit(budgets, { url, preset, profile, isPublic }) {
  if (profile === "cv-resilience") {
    runCvResilienceAudit(budgets, { url })
    return
  }
  if (profile) {
    const runs = resolveProfileRuns(budgets, { profile, baseUrl: url })
    const failed = []
    for (const run of runs) {
      const res = runSingleLighthouse(run)
      if (!res.ok) failed.push(...res.violations.map((v) => `[${run.name}] ${v}`))
    }
    if (failed.length > 0) {
      console.error("\nProfile Lighthouse budget violations:")
      for (const v of failed) console.error(`  - ${v}`)
      process.exit(1)
    }
    console.log(`\n✓ All ${runs.length} "${profile}" profile Lighthouse runs passed.`)
    return
  }
  if (!url) {
    console.error("Usage: npm run perf:lighthouse -- --url http://localhost:3000/ [--preset mobile|desktop] [--profile cv|cv-resilience] [--public]")
    process.exit(2)
  }
  const budget = budgets.lighthouse?.[preset]
  if (!budget) {
    console.error(`Unknown preset "${preset}". Use "mobile" or "desktop".`)
    process.exit(2)
  }
  const result = runSingleLighthouse({ url, preset, budget, checkSeo: isPublic, name: null })
  if (!result.ok) {
    console.error("Lighthouse budget violations:")
    for (const v of result.violations) console.error(`  - ${v}`)
    process.exit(1)
  }
  console.log("✓ Lighthouse budgets passed.")
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const args = parseArgs(process.argv.slice(2))
  const budgets = JSON.parse(readFileSync(DEFAULT_BUDGETS_PATH, "utf8"))
  if (args.mode === "lighthouse") runLighthouseAudit(budgets, args)
  else runBundleCheck(budgets)
}
