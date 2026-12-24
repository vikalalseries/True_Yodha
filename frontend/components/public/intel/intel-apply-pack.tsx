"use client"

import Link from "next/link"
import { ArrowRight, Compass } from "lucide-react"

import { rupees, sellable, useCatalogue } from "@/lib/use-catalogue"
import { formatCount } from "@/lib/format"
import { MYRO_COINS_POLICY, jobsFor } from "@/lib/xp-policy"
import "./intel-apply-pack.css"

const POINTS = [
  `${formatCount(MYRO_COINS_POLICY.packCoins)} Myro Coins: ${jobsFor(MYRO_COINS_POLICY.packCoins)} jobs tailored, applied and prepped`,
  "3 months of CV support from a named reviewer, or a LinkedIn rewrite",
  "A 30-minute call on WhatsApp. First draft within 24 hours",
]

/** The paid offer follows the live market evidence that informs it. */
export function IntelApplyPack() {
  const pack = sellable(useCatalogue().data, "apply_pack")
  return (
    <section className="tm-intel-plan" aria-labelledby="intel-plan-title">
      <div className="tm-intel-plan-card">
        <div className="tm-intel-plan-head">
          <span className="tm-intel-plan-icon" aria-hidden>
            <Compass size={22} strokeWidth={1.5} />
          </span>
          <div>
            <p className="tm-intel-plan-kicker">When a job matters</p>
            <h2 id="intel-plan-title">The Apply Pack.</h2>
          </div>
        </div>

        <ul className="tm-intel-plan-points">
          {POINTS.map((point) => <li key={point}>{point}</li>)}
        </ul>

        <div className="tm-intel-plan-foot">
          {pack ? (
            <p className="tm-intel-plan-price">
              <strong>{rupees(pack.price_paise)}</strong> <span>once</span>
            </p>
          ) : null}
          <Link href="/signup" className="tm-intel-plan-cta">
            Start with your free score <ArrowRight size={16} strokeWidth={1.5} aria-hidden />
          </Link>
        </div>
      </div>
    </section>
  )
}
