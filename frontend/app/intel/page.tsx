import type { Metadata } from "next"
import { Suspense } from "react"
import { PublicTopNav } from "@/components/public/top-nav"
import { PublicFooter } from "@/components/public/public-footer"
import { IntelSurface } from "@/components/market/intel-surface"
import { IntelSkeleton } from "@/components/loading/page-skeletons"

const BASE = "https://www.himyro.com"

export const metadata: Metadata = {
  title: "Myro Intel — Live Career Signals",
  description: "Explore live hiring demand across roles, companies, locations, and skills with Myro Intel.",
  alternates: { canonical: `${BASE}/intel` },
  robots: { index: true, follow: true },
  openGraph: {
    title: "Myro Intel — Live Career Signals",
    description: "Explore live hiring demand across roles, companies, locations, and skills with Myro Intel.",
    type: "website",
    url: `${BASE}/intel`,
  },
  twitter: {
    card: "summary_large_image",
    title: "Myro Intel — Live Career Signals",
    description: "Explore live hiring demand across roles, companies, locations, and skills with Myro Intel.",
  },
}

export default function IntelPage() {
  return (
    <div className="tm-page-canvas" style={{ height: "100dvh", width: "100vw", maxWidth: "100vw", display: "flex", flexDirection: "column", position: "relative", overflow: "hidden" }}>
      <PublicTopNav active="intel" />
      <div style={{ flex: 1, width: "100%", minWidth: 0, overflowY: "auto", overflowX: "hidden", position: "relative", zIndex: 2 }}>
        <Suspense fallback={<IntelSkeleton />}>
          <IntelSurface />
        </Suspense>
        <PublicFooter />
      </div>
    </div>
  )
}
