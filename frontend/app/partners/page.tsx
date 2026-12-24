import type { Metadata } from "next"
import { PublicTopNav } from "@/components/public/top-nav"
import { PublicFooter } from "@/components/public/public-footer"
import { PartnersDashboard } from "@/components/partners/partners-dashboard"
import { hiringPanel, jobs, type SkillDemand } from "@/lib/api"
import "./partners.css"

/**
 * /partners: the hiring dashboard a dean, a course provider or a talent team
 * lands on (myro.co.in redirects here). Headline figures are open; the cut to
 * one college's streams or one team's accounts is what a call is for.
 */
const BASE = "https://www.himyro.com"
const CITIES = ["Bengaluru", "Mumbai", "Delhi NCR", "Hyderabad", "Pune", "Chennai"]

export const revalidate = 3600

const title = "What employers in India ask of early-career hires | Myro Research"
const description =
  "Entry-level openings by stream, the skills they name, and live demand by city and sector, read from employers' own careers pages."

export const metadata: Metadata = {
  title,
  description,
  alternates: { canonical: `${BASE}/partners` },
  robots: { index: true, follow: true },
  openGraph: { title, description, type: "website", url: `${BASE}/partners` },
}

export default async function PartnersPage() {
  // Each read stands alone: a missing one drops its chart, never the page.
  const [panel, ...cities] = await Promise.allSettled([
    hiringPanel.get(),
    ...CITIES.map((city) => jobs.skillDemand(city, "all", 12)),
  ])
  return (
    <>
      <PublicTopNav />
      <main>
        <PartnersDashboard
          panel={panel.status === "fulfilled" ? panel.value : null}
          cities={cities.flatMap((read) => (read.status === "fulfilled" ? [read.value as SkillDemand] : []))}
        />
      </main>
      <PublicFooter />
    </>
  )
}
