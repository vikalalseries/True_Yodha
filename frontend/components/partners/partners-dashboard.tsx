import Link from "next/link"
import { buttonVariants } from "@/components/ui/button"
import { BarList, PickPanel, type PickGroup } from "@/components/partners/pick-panel"
import type { HiringPanelResponse, SkillDemand } from "@/lib/api"
import { formatCount, formatDate } from "@/lib/format"
import edition from "@/lib/partners/campus-2026-12.json"

const CALL = "https://calendly.com/himyro/myro-discovery?utm_source=himyro&utm_medium=web&utm_campaign=partners"

/** Labels the taxonomy uses for almost any job. They rank high in every city
 *  and tell a curriculum committee nothing. */
const BROAD = new Set([
  "Banking", "Business Management", "Business Operations", "Collaboration", "Communication",
  "Computer Science", "Consulting", "Finance", "Leadership", "Management", "Operations",
  "Sales", "Software Development", "Software Solutions",
])

const DOWNLOADS = [
  { name: "Campus Hiring Brief", who: "Placement heads and deans", pages: "3 pages", href: "/downloads/myro-campus-hiring-brief-2026-12.pdf" },
  { name: "Talent and Growth Teams Brief", who: "Staffing, RPO and sales teams", pages: "2 pages", href: "/downloads/myro-b2b-hiring-brief-2026-12.pdf" },
  { name: "Introduction to Myro Research", who: "Anyone new to us", pages: "6 slides", href: "/downloads/myro-intro-deck.pdf" },
]

const TEAMS = [
  { who: "Colleges", decision: "What to teach, and which recruiters to call.", get: "Your streams beside what early-career openings ask for, on one page for a Board of Studies." },
  { who: "Course providers", decision: "Which course to build next.", get: "Live openings that name each skill you teach, by city and experience." },
  { who: "Talent and growth teams", decision: "Which accounts are hiring, and for what.", get: "Your account list, by role, city and experience." },
]

const share = (part: number, whole: number) => (100 * part) / whole
const percent = (value: number) => `${value.toFixed(1)}%`
const skillName = (skill: string) => skill.replace(/\s*\([^)]*\)\s*$/, "") || skill

export function cityGroups(cities: SkillDemand[]): PickGroup[] {
  return cities
    .map((city) => ({
      key: city.city,
      note: `Live openings in ${city.city} at every experience level${city.computed_at ? `, ${formatDate(city.computed_at)}` : ""}. Broad labels such as Consulting and Management are left out.`,
      rows: city.skills
        .filter((item) => !BROAD.has(skillName(item.skill)))
        .slice(0, 5)
        .map((item) => ({
          label: skillName(item.skill),
          value: item.roles,
          shown: formatCount(item.roles),
          detail: `${formatCount(item.companies)} employers`,
        })),
    }))
    .filter((group) => group.rows.length >= 3)
}

const asked: PickGroup[] = edition.asks.map((ask) => ({
  key: ask.stream,
  note: `Share of ${formatCount(ask.readable)} openings accepting two years or less whose text names each item, ${formatDate(ask.asOf)}.`,
  rows: ask.items.map(([label, value]) => ({ label: String(label), value: Number(value), shown: percent(Number(value)) })),
}))

const entry = edition.openAtTwoYears.map((row) => ({
  label: row.stream,
  value: share(row.open, row.stated),
  shown: percent(share(row.open, row.stated)),
  detail: `${formatCount(row.open)} of ${formatCount(row.stated)}`,
}))

export function PartnersDashboard({ panel, cities }: { panel: HiringPanelResponse | null; cities: SkillDemand[] }) {
  const cityRows = cityGroups(cities)
  const sectors = panel ? [...panel.sectors].sort((a, b) => b.live_roles - a.live_roles).slice(0, 8) : []
  return (
    <div className="pd-root">
      <header className="pd-head">
        <p className="pd-eyebrow">Myro Research</p>
        <h1>What large employers in India ask of early-career hires</h1>
        <p className="pd-lede">
          Read from the employers&apos; own careers pages, for colleges, course providers and talent teams planning 2027.
        </p>
        <div className="pd-actions">
          <a className={buttonVariants({ size: "lg" })} href={CALL} target="_blank" rel="noreferrer">Book a walkthrough</a>
          <Link className={buttonVariants({ size: "lg", variant: "neutral" })} href="/institutions">Register a college</Link>
        </div>
        {panel ? (
          <p className="pd-live">
            <b>{formatCount(panel.coverage.live_roles_tracked)}</b> live openings, updated {formatDate(panel.computed_at)}
          </p>
        ) : null}
      </header>

      <section className="pd-panel" aria-labelledby="pd-entry">
        <h2 id="pd-entry">One in four finance openings takes two years or less. In software, one in fourteen.</h2>
        <BarList rows={entry} max={30} />
        <p className="pd-src">
          Share of unique openings that accept two years or less, of those that state a minimum. {edition.edition} edition, read {formatDate(edition.asOf)}.
        </p>
      </section>

      <section className="pd-panel" aria-labelledby="pd-asks">
        <h2 id="pd-asks">What those openings ask for</h2>
        <PickPanel label="Stream" groups={asked} max={75} />
      </section>

      {cityRows.length > 0 ? (
        <section className="pd-panel" aria-labelledby="pd-city">
          <h2 id="pd-city">Skills in demand by city</h2>
          <PickPanel label="City" groups={cityRows} />
        </section>
      ) : null}

      {panel && sectors.length > 0 ? (
        <section className="pd-panel" aria-labelledby="pd-sector">
          <h2 id="pd-sector">Live openings by sector</h2>
          <BarList
            max={sectors[0].live_roles}
            rows={sectors.map((row) => ({
              label: row.sector,
              value: row.live_roles,
              shown: formatCount(row.live_roles),
              detail: `${formatCount(row.employers)} employers`,
            }))}
          />
          <p className="pd-src">
            {formatDate(panel.computed_at)}. <Link className="tm-link" href="/hiring">Roles and skills for every sector</Link>
          </p>
        </section>
      ) : null}

      <section className="pd-panel" aria-labelledby="pd-teams">
        <h2 id="pd-teams">Cut to your streams or accounts</h2>
        <dl className="pd-teams">
          {TEAMS.map((team) => (
            <div key={team.who}>
              <dt>{team.who}</dt>
              <dd>{team.decision}</dd>
              <dd>{team.get}</dd>
            </div>
          ))}
        </dl>
      </section>

      <section className="pd-panel" aria-labelledby="pd-files">
        <h2 id="pd-files">{edition.edition} briefs</h2>
        <ul className="pd-files">
          {DOWNLOADS.map((file) => (
            <li key={file.href}>
              <a href={file.href} target="_blank" rel="noreferrer">{file.name}</a>
              <span>{file.who}</span>
              <span>PDF, {file.pages}</span>
            </li>
          ))}
        </ul>
      </section>

      <section className="pd-method" aria-labelledby="pd-method">
        <h2 id="pd-method">How we count</h2>
        <p>
          This is a panel of large employers in India, including Indian banks and IT firms. Small firms and campus-only drives are outside it.
          Everything here comes from public job listings. No student or candidate data is used or sold.
        </p>
        <p>
          <b>Correction, 24 Dec 2026.</b> Earlier editions said a third of closed roles stayed advertised on job boards. We withdraw that figure:
          our check had read some listings at the wrong address, and it never covered job boards.
        </p>
      </section>
    </div>
  )
}
