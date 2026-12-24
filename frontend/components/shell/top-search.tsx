"use client"

/**
 * The one search in the top bar (#80): jobs, companies, your tailored CVs and
 * pages. Ctrl K or ⌘K opens it.
 */
import { useEffect, useState } from "react"
import Link from "next/link"
import { useRouter } from "next/navigation"
import { useQuery } from "@tanstack/react-query"
import { Search } from "lucide-react"

import { cv, jobs } from "@/lib/api"
import type { CVVersion, GlobalJobHit } from "@/lib/api"
import { dataKeys } from "@/lib/domain-data"
import { useDebouncedValue } from "@/lib/hooks/use-debounced-value"
import { useGlobalJobSearch } from "@/lib/hooks/use-global-job-search"
import { CONTENT_NAV } from "@/lib/nav-items"
import { companyHref } from "@/components/companies/company-link"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog"
import "./top-search.css"

export interface SearchResult {
  group: "Jobs" | "Companies" | "Your CVs" | "Pages"
  label: string
  meta?: string
  href: string
}

const PAGES: SearchResult[] = [
  { label: "Jobs", href: "/market" },
  { label: "Collections", href: "/collections" },
  { label: "CV", href: "/cv" },
  { label: "Preparation", href: "/preparations" },
  { label: "Profile", href: "/me" },
  { label: "Myro Coins", href: "/coins" },
  ...CONTENT_NAV.map((item) => ({ label: item.label, href: item.href })),
].map((page) => ({ group: "Pages" as const, ...page }))

const CV_LIMIT = 5
const COMPANY_LIMIT = 5

export function searchResults(
  query: string,
  found: { jobs: GlobalJobHit[]; companies: string[]; versions: CVVersion[] },
): SearchResult[] {
  const term = query.trim().toLowerCase()
  const has = (...parts: (string | null | undefined)[]) =>
    parts.some((part) => part?.toLowerCase().includes(term))

  const seen = new Set<string>()
  const cvs: SearchResult[] = []
  for (const v of [...found.versions].sort((a, b) => b.created_at.localeCompare(a.created_at))) {
    if (cvs.length === CV_LIMIT) break
    if (!term || !v.job_id || seen.has(v.job_id)) continue
    if (!has(v.title, v.job_title, v.company_name)) continue
    seen.add(v.job_id)
    cvs.push({
      group: "Your CVs",
      label: v.job_title ?? v.title ?? "Tailored CV",
      meta: v.company_name ?? undefined,
      href: `/cv?jobId=${encodeURIComponent(v.job_id)}`,
    })
  }

  return [
    // The same door /market's own corpus hits open.
    ...found.jobs.map((hit): SearchResult => ({
      group: "Jobs",
      label: hit.job_title,
      meta: hit.company_name ?? undefined,
      href: `/intel?q=${encodeURIComponent(hit.job_title)}`,
    })),
    ...found.companies.map((name): SearchResult => ({
      group: "Companies",
      label: name,
      href: companyHref(name),
    })),
    ...cvs,
    ...PAGES.filter((page) => !term || has(page.label)),
  ]
}

export function SearchResultList({
  results,
  active,
  onPick,
}: {
  results: SearchResult[]
  active: number
  onPick: () => void
}) {
  if (results.length === 0) return <p className="tm-search-empty">Nothing matches.</p>
  return (
    <div id="tm-search-results" role="listbox" aria-label="Results" className="tm-search-results">
      {results.map((r, i) => (
        <div key={`${r.group}:${r.href}:${i}`} role="presentation">
          {r.group !== results[i - 1]?.group ? <p className="tm-search-group">{r.group}</p> : null}
          <Link
            id={`tm-search-${i}`}
            role="option"
            aria-selected={i === active}
            href={r.href}
            onClick={onPick}
            className="tm-search-option tm-control-focus"
          >
            <span>{r.label}</span>
            {r.meta ? <span className="tm-search-meta">{r.meta}</span> : null}
          </Link>
        </div>
      ))}
    </div>
  )
}

function SearchPanel({ token, close }: { token: string; close: () => void }) {
  const router = useRouter()
  const [query, setQuery] = useState("")
  const [active, setActive] = useState(0)
  const term = useDebouncedValue(query, 200).trim()

  const hits = useGlobalJobSearch(query, { limit: 6 })
  const companies = useQuery({
    queryKey: ["company-search", term] as const,
    queryFn: () => jobs.searchCompanies(term, COMPANY_LIMIT),
    enabled: term.length >= 2,
    staleTime: 60 * 1000,
  })
  const versions = useQuery({
    queryKey: dataKeys.cvVersions(null),
    queryFn: () => cv.versions.list(token),
    staleTime: 60 * 1000,
  })

  const results = searchResults(query, {
    jobs: hits.hits,
    companies: companies.data ?? [],
    versions: versions.data?.versions ?? [],
  })

  function onKeyDown(e: React.KeyboardEvent) {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault()
      const step = e.key === "ArrowDown" ? 1 : -1
      const next = (active + step + results.length) % (results.length || 1)
      setActive(next)
      document.getElementById(`tm-search-${next}`)?.scrollIntoView({ block: "nearest" })
    } else if (e.key === "Enter" && results[active]) {
      e.preventDefault()
      router.push(results[active].href)
      close()
    }
  }

  return (
    <>
      <input
        className="tm-input tm-search-input"
        type="search"
        role="combobox"
        aria-expanded
        aria-controls="tm-search-results"
        aria-activedescendant={results[active] ? `tm-search-${active}` : undefined}
        aria-label="Search jobs, companies, CVs and pages"
        placeholder="Type a job, company, CV or page"
        autoComplete="off"
        value={query}
        onChange={(e) => {
          setQuery(e.target.value)
          setActive(0)
        }}
        onKeyDown={onKeyDown}
      />
      <SearchResultList results={results} active={active} onPick={close} />
    </>
  )
}

/** `hotkey` goes on one instance only: the app's desktop bar. */
export function TopSearch({ token, hotkey = false }: { token: string | null; hotkey?: boolean }) {
  const [open, setOpen] = useState(false)

  useEffect(() => {
    if (!hotkey) return
    const onKey = (e: KeyboardEvent) => {
      if (!(e.metaKey || e.ctrlKey) || e.key.toLowerCase() !== "k") return
      e.preventDefault()
      setOpen(true)
    }
    window.addEventListener("keydown", onKey)
    return () => window.removeEventListener("keydown", onKey)
  }, [hotkey])

  if (!token) return null
  return (
    <>
      <Button
        variant="neutral"
        size="sm"
        className="tm-search-trigger"
        aria-label="Search"
        aria-haspopup="dialog"
        onClick={() => setOpen(true)}
      >
        <Search size={16} strokeWidth={1.5} aria-hidden />
        <span className="tm-search-hint">Search jobs, companies, CVs, pages</span>
        <kbd className="tm-search-kbd">Ctrl K</kbd>
      </Button>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent /* Sits high, so a phone keyboard does not cover the results. */
          className="top-[12%] translate-y-0 sm:max-w-lg" showCloseButton={false}>
          <DialogTitle className="sr-only">Search Myro</DialogTitle>
          <SearchPanel token={token} close={() => setOpen(false)} />
        </DialogContent>
      </Dialog>
    </>
  )
}
