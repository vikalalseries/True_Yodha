import type { Metadata } from "next"
import { PublicTopNav } from "@/components/public/top-nav"
import { PublicFooter } from "@/components/public/public-footer"
import { GhostIndexWithdrawal } from "@/components/ghost-index/ghost-index-withdrawal"

/**
 * /ghost-index — dated withdrawal notice while closed-role evidence is rebuilt.
 *
 * Kept live with no rates, no employer names and no Dataset JSON-LD until the
 * rebuilt verification pipeline is audited end-to-end (marketing/OUTREACH.md §2C).
 */
const BASE = "https://www.himyro.com"

export const metadata: Metadata = {
  title: "Ghost Job Index — Notice of withdrawal | Myro",
  description:
    "Myro withdrew the Ghost Job Index figures on 24 December 2026 while rebuilding how closed roles are verified against employer hiring systems. Live hiring data remains available by sector.",
  alternates: { canonical: `${BASE}/ghost-index` },
  robots: { index: false, follow: true },
  openGraph: {
    title: "Ghost Job Index — Notice of withdrawal | Myro",
    description:
      "Ghost Job Index figures were withdrawn on 24 December 2026 while Myro rebuilds its closed-role verification.",
    type: "website",
    url: `${BASE}/ghost-index`,
  },
  twitter: {
    card: "summary",
    title: "Ghost Job Index — Notice of withdrawal | Myro",
    description:
      "Ghost Job Index figures were withdrawn on 24 December 2026 while Myro rebuilds its closed-role verification.",
  },
}

export default function GhostIndexPage() {
  const jsonLd = [
    {
      "@context": "https://schema.org",
      "@type": "BreadcrumbList",
      itemListElement: [
        { "@type": "ListItem", position: 1, name: "Home", item: BASE },
        { "@type": "ListItem", position: 2, name: "Ghost Job Index", item: `${BASE}/ghost-index` },
      ],
    },
  ]

  return (
    <>
      <script type="application/ld+json" dangerouslySetInnerHTML={{ __html: JSON.stringify(jsonLd) }} />
      <PublicTopNav />
      <main>
        <GhostIndexWithdrawal />
      </main>
      <PublicFooter />
    </>
  )
}
