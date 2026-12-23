/**
 * Word-level Grammarly-style diff & JD excerpt highlighting utilities.
 *
 * Pure, zero dependencies, O(N*M) LCS on tokenized words (CV bullets are
 * ~20–60 words, so the table is <4k cells and runs in <0.1ms).
 */

export type DiffKind = "same" | "del" | "ins"

export interface DiffToken {
  kind: DiffKind
  text: string
}

export interface TextSegment {
  text: string
  match: boolean
}

/** Split text into alternating word/punctuation tokens and whitespace runs so
 *  exact spacing survives round-tripping through the diff. */
function tokenize(text: string): string[] {
  return text.match(/\S+|\s+/g) ?? []
}

function normalizeForCompare(text: string): string {
  return text.replace(/\s+/g, " ").trim()
}

/** True when `after` makes an actual text change over `before`. */
export function hasVisibleChange(before: string, after: string): boolean {
  return normalizeForCompare(before) !== normalizeForCompare(after)
}

/** Word-level LCS diff between `before` and `after`, coalescing adjacent runs
 *  of the same kind into clean spans ready for red (`del`) vs green (`ins`) UI. */
export function diffWords(before: string, after: string): DiffToken[] {
  const a = tokenize(before.trim())
  const b = tokenize(after.trim())
  if (a.length === 0 && b.length === 0) return []
  if (a.length === 0) return [{ kind: "ins", text: after.trim() }]
  if (b.length === 0) return [{ kind: "del", text: before.trim() }]

  const m = a.length
  const n = b.length
  // Guard pathological huge inputs (should never happen on a CV bullet).
  if (m * n > 40_000) {
    if (before.trim() === after.trim()) return [{ kind: "same", text: before.trim() }]
    return [
      { kind: "del", text: before.trim() },
      { kind: "same", text: " " },
      { kind: "ins", text: after.trim() },
    ]
  }

  // Standard LCS DP table (flat Uint16Array for speed & minimal allocation).
  const width = n + 1
  const dp = new Uint16Array((m + 1) * width)
  for (let i = m - 1; i >= 0; i -= 1) {
    for (let j = n - 1; j >= 0; j -= 1) {
      if (a[i] === b[j]) {
        dp[i * width + j] = dp[(i + 1) * width + (j + 1)] + 1
      } else {
        const down = dp[(i + 1) * width + j]
        const right = dp[i * width + (j + 1)]
        dp[i * width + j] = down >= right ? down : right
      }
    }
  }

  const raw: DiffToken[] = []
  let i = 0
  let j = 0
  while (i < m && j < n) {
    if (a[i] === b[j]) {
      raw.push({ kind: "same", text: a[i] })
      i += 1
      j += 1
    } else if (dp[(i + 1) * width + j] >= dp[i * width + (j + 1)]) {
      raw.push({ kind: "del", text: a[i] })
      i += 1
    } else {
      raw.push({ kind: "ins", text: b[j] })
      j += 1
    }
  }
  while (i < m) {
    raw.push({ kind: "del", text: a[i] })
    i += 1
  }
  while (j < n) {
    raw.push({ kind: "ins", text: b[j] })
    j += 1
  }

  // Coalesce adjacent del/ins runs separated only by a matching space (e.g. when
  // replacing "data-pipeline" with "data management and pipeline", LCS can align
  // the single trailing space after "data-pipeline" with the space after "data").
  const compacted: DiffToken[] = []
  for (let k = 0; k < raw.length; k += 1) {
    const tok = raw[k]
    const prev = compacted[compacted.length - 1]
    const next = raw[k + 1]
    if (
      tok.kind === "same" &&
      /^\s+$/.test(tok.text) &&
      prev &&
      next &&
      prev.kind === next.kind &&
      prev.kind !== "same"
    ) {
      prev.text += tok.text
      continue
    }
    if (prev && prev.kind === tok.kind) {
      prev.text += tok.text
    } else {
      compacted.push({ ...tok })
    }
  }
  const merged = compacted
  // Trim trailing/leading spaces off del/ins spans into adjacent same spans for
  // crisp Grammarly pill edges.
  const polished: DiffToken[] = []
  const push = (kind: DiffKind, text: string) => {
    if (!text) return
    const prev = polished[polished.length - 1]
    if (prev && prev.kind === kind) prev.text += text
    else polished.push({ kind, text })
  }
  for (const tok of merged) {
    if (tok.kind === "same") {
      push("same", tok.text)
      continue
    }
    const lead = tok.text.match(/^\s+/)?.[0] ?? ""
    const trail = tok.text.match(/\s+$/)?.[0] ?? ""
    const core = tok.text.slice(lead.length, tok.text.length - trail.length)
    if (lead) push("same", lead)
    if (core) push(tok.kind, core)
    if (trail) push("same", trail)
  }
  return polished
}

export interface SkillItem {
  text: string
  changed: boolean
}

/** Commas, semicolons, pipes, bullets and new lines separate skills, except
 *  inside brackets: "AWS (S3, EC2)" is one skill. */
const SKILL_SEPARATOR = /[,;|•\n]+(?![^()]*\))/

/** Compare two skills lines skill by skill. A word diff interleaves two lists
 *  until neither can be read, so each side stays whole and only the skills the
 *  other side lacks are marked. Order and case do not count as a change. */
export function diffSkillLines(before: string, after: string): { before: SkillItem[]; after: SkillItem[] } {
  const split = (line: string) => line.split(SKILL_SEPARATOR).map(s => s.trim()).filter(Boolean)
  const key = (skill: string) => skill.replace(/\s+/g, " ").toLowerCase()
  const mark = (items: string[], other: string[]) => {
    const kept = new Set(other.map(key))
    return items.map(text => ({ text, changed: !kept.has(key(text)) }))
  }
  const a = split(before)
  const b = split(after)
  return { before: mark(a, b), after: mark(b, a) }
}

function escapeRegExp(str: string): string {
  return str.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")
}

/** Split `text` into matched/unmatched segments for highlighting skill terms
 *  inside JD quotes or full JD paragraphs (case-insensitive, word-bounded). */
export function highlightTerms(text: string, terms: string[]): TextSegment[] {
  if (!text) return []
  const cleaned = Array.from(
    new Set(terms.map(t => t.trim()).filter(t => t.length >= 2)),
  ).sort((a, b) => b.length - a.length)
  if (cleaned.length === 0) return [{ text, match: false }]

  const pattern = new RegExp(
    `(${cleaned.map(t => `(?<!\\w)${escapeRegExp(t)}(?!\\w)`).join("|")})`,
    "gi",
  )
  const parts = text.split(pattern)
  const out: TextSegment[] = []
  for (const part of parts) {
    if (!part) continue
    const isMatch = cleaned.some(t => t.toLowerCase() === part.toLowerCase())
    out.push({ text: part, match: isMatch })
  }
  return out
}

const JD_HEADING_SPLIT =
  /(?<=[.!?])\s+(?=(?:Minimum qualifications:|Preferred qualifications:|Basic qualifications:|Responsibilities:|Key responsibilities:|What you(?:'|’)?ll do:|Requirements:|About the job:|About the role:|Qualifications:))/i

/** Turn a raw/flattened job description into scannable paragraphs, splitting on
 *  blank lines and common inline section headings. */
export function splitJdParagraphs(jd: string): string[] {
  const raw = jd.trim()
  if (!raw) return []
  const blocks = raw.split(/\n{2,}|\r\n\r\n/)
  const out: string[] = []
  for (const block of blocks) {
    const line = block.replace(/\s+/g, " ").trim()
    if (!line) continue
    for (const part of line.split(JD_HEADING_SPLIT)) {
      const cleaned = part.trim()
      if (cleaned) out.push(cleaned)
    }
  }
  return out
}

/** Client-side fallback excerpt extractor when a card arrived without server
 *  `jd_excerpts` (e.g. cached plan or test fixture with full JD text). */
export function extractClientExcerpts(jd: string, terms: string[], max = 2): string[] {
  if (!jd.trim() || terms.length === 0) return []
  const cleaned = terms.map(t => t.trim()).filter(t => t.length >= 2)
  if (cleaned.length === 0) return []
  const sentences = splitJdParagraphs(jd).flatMap(p =>
    p.split(/(?<=[.!?])\s+(?=[A-Z0-9"“(])/).map(s => s.trim()).filter(Boolean),
  )
  const hits: string[] = []
  const seen = new Set<string>()
  for (const sentence of sentences) {
    if (sentence.length < 12) continue
    const lower = sentence.toLowerCase()
    const matched = cleaned.some(t => {
      const re = new RegExp(`(?<!\\w)${escapeRegExp(t)}(?!\\w)`, "i")
      return re.test(lower)
    })
    if (!matched) continue
    const key = lower
    if (seen.has(key)) continue
    seen.add(key)
    hits.push(sentence.length > 280 ? `${sentence.slice(0, 279).trimEnd()}…` : sentence)
    if (hits.length >= max) break
  }
  return hits
}
