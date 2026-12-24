import type { Metadata } from "next"
import { PublicTopNav } from "@/components/public/top-nav"
import { PublicFooter } from "@/components/public/public-footer"
import { GhostIndexMethodArchive } from "@/components/ghost-index/ghost-index-withdrawal"

/**
 * /ghost-index/method — archived v2 method behind the withdrawn index.
 */
const BASE = "https://www.himyro.com"

export const metadata: Metadata = {
  title: "Ghost Job Index method (withdrawn) | Myro",
  description:
    "Archived methodology for the withdrawn Ghost Job Index (v2). All Ghost Job Index figures were withdrawn on 24 December 2026 while Myro rebuilds closed-role verification.",
  alternates: { canonical: `${BASE}/ghost-index/method` },
  robots: { index: false, follow: true },
  openGraph: {
    title: "Ghost Job Index method (withdrawn) — Myro",
    description:
      "Archived v2 specification for the Ghost Job Index, withdrawn on 24 December 2026 while closed-role verification is rebuilt.",
    type: "article",
    url: `${BASE}/ghost-index/method`,
  },
}

export default function GhostIndexMethodPage() {
  return (
    <>
      <PublicTopNav />
      <main>
        <GhostIndexMethodArchive />
      </main>
      <PublicFooter />
    </>
  )
}
