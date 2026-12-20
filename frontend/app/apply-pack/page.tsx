"use client"

/**
 * Public Apply Pack & Continuous CV Support page (ENG2/ENG3/ENG5 + 2026-12-20).
 *
 * Lives OUTSIDE `(authed)` so cold LinkedIn Services CV writing leads land on
 * the real offer with utm_source=linkedin_services preserved, instead of being
 * bounced straight to /login by AppShell. Signed-in users get the authed top
 * strip via PublicTopNav, pay via Razorpay, and immediately submit their CV
 * rewrite brief right on this page.
 */

import { useEffect, useState } from "react"
import Image from "next/image"
import Link from "next/link"
import { useQuery } from "@tanstack/react-query"

import { ApplyPackBuy } from "@/components/apply-pack/apply-pack-buy"
import { CVRewriteCard } from "@/components/apply-pack/cv-rewrite-card"
import { heldCheck, useHumanChecks } from "@/components/apply-pack/use-human-checks"
import { PublicFooter } from "@/components/public/public-footer"
import { PublicTopNav } from "@/components/public/top-nav"
import { SaleOffer, SalePage } from "@/components/sale-gate"
import { humanCheckSlots } from "@/lib/api"
import { clearApplyPackReturn, stashApplyPackReturn } from "@/lib/apply-pack-return"
import { captureAttribution } from "@/lib/attribution"
import { formatCount, formatDateTime } from "@/lib/format"
import { useSession } from "@/lib/hooks/use-auth"
import { rupees, sellable, useCatalogue } from "@/lib/use-catalogue"
import { MYRO_COINS_POLICY, jobsFor } from "@/lib/xp-policy"
import "@/components/apply-pack/apply-pack.css"

export default function ApplyPackPage() {
  const { token, ready } = useSession()
  const [signupHref, setSignupHref] = useState("/signup")
  const [loginHref, setLoginHref] = useState("/login")
  const catalogueQ = useCatalogue()
  const checksQ = useHumanChecks(token)
  const slotsQ = useQuery({
    queryKey: ["apply-pack", "human-check-slots"],
    queryFn: () => humanCheckSlots.get(),
    staleTime: 60 * 1000,
    refetchOnWindowFocus: false,
    retry: 1,
  })

  useEffect(() => {
    captureAttribution(window.location.href)
    const source = new URLSearchParams(window.location.search).get("utm_source")
    if (source) {
      const q = `?utm_source=${encodeURIComponent(source)}`
      setSignupHref(`/signup${q}`)
      setLoginHref(`/login${q}`)
    }
  }, [])

  useEffect(() => {
    if (token) clearApplyPackReturn()
  }, [token])

  const pack = catalogueQ.data?.products.find((p) => p.alias === "apply_pack")
  const fullPack = sellable(catalogueQ.data, "filing_intake")
  const checks = checksQ.data ?? []
  const held = heldCheck(checks)
  const activeCVCheck = checks.find((c) => c.kind === "cv_rewrite" || c.kind === "cv_job") ?? null
  const ownsCheck = Boolean(held || activeCVCheck)
  const price = pack ? rupees(pack.price_paise) : "₹199"
  const packCoins = pack ? pack.coins : MYRO_COINS_POLICY.packCoins
  const slots = slotsQ.data ?? null

  return (
    <SalePage pitch={ownsCheck ? false : true}>
      <div className="ap-shell">
        <PublicTopNav />
        <main className="ap-page tm-page-enter">
          <header className="ap-head">
            <p className="ap-kicker">Human CV Writing · 3 Months Continuous Support</p>
            <h1>Continuous CV support until you land your job.</h1>
            <p>
              Rewritten by a real reviewer — not AI — and backed for a full quarter (3 months) as you apply, tailor, and interview. Bought once, no subscription.
            </p>
          </header>

          {slots ? (
            <section className="ap-reviewer" aria-label="Your reviewer">
              <Image
                className="ap-reviewer-avatar"
                src="/reviewer/shivam-pathak.jpg"
                alt="Shivam Pathak"
                width={56}
                height={56}
              />
              <div className="ap-reviewer-copy">
                <strong>Shivam Pathak</strong>
                <span>MBA IIM Lucknow · Nearly 5,000 CVs rewritten · Data &amp; AI</span>
                <span className="ap-reviewer-slots">
                  {slots.slots_open > 0
                    ? `${slots.slots_open} of ${slots.capacity} review slots open now · first draft back in ${slots.check_hours}h`
                    : `All ${slots.capacity} slots busy · next ready by ${formatDateTime(slots.ready_by)}`}
                </span>
              </div>
            </section>
          ) : null}

          <ul className="ap-contents">
            <li>
              <span className="ap-k">CV support</span>
              <span>
                <strong>Continuous CV support for 3 months (1 quarter) until you land a job.</strong> Full CV rewrite (or LinkedIn rewrite) back within 24 hours, plus ongoing CV updates as you apply and shortlist.
              </span>
            </li>
            <li>
              <span className="ap-k">Call</span>
              <span>30-minute walkthrough call with your reviewer, booked on WhatsApp</span>
            </li>
            <li>
              <span className="ap-k">Myro Coins</span>
              <span>{formatCount(packCoins)} · enough to tailor, apply &amp; prep for {jobsFor(packCoins)} live MNC jobs on Myro</span>
            </li>
            <li>
              <span className="ap-k">Price</span>
              <span>{price}, one-time (no subscription)</span>
            </li>
          </ul>

          {token && ownsCheck ? (
            <CVRewriteCard token={token} />
          ) : null}

          {ready && !token ? (
            <div className="ap-auth-cta">
              <Link
                className="tm-btn-primary"
                href={signupHref}
                onClick={() => stashApplyPackReturn()}
              >
                Create account to start · {price}
              </Link>
              <Link
                className="tm-link"
                href={loginHref}
                onClick={() => stashApplyPackReturn()}
              >
                Already have an account? Sign in
              </Link>
            </div>
          ) : token && !ownsCheck ? (
            <ApplyPackBuy surface="pack" label="Get 3-month CV support" />
          ) : null}

          {fullPack ? (
            <SaleOffer>
              <section className="ap-upgrade" aria-label="Full 3-call pack">
                <div>
                  <strong>Want CV + LinkedIn + job-search calls together?</strong>
                  <p>
                    The {rupees(fullPack.price_paise)} pack includes {formatCount(fullPack.coins)} coins, 3-month CV support, full LinkedIn rewrite, a search &amp; AI workflow call, and Myro filing on company career pages.
                  </p>
                </div>
                <Link className="tm-link" href="/filing">
                  See the {rupees(fullPack.price_paise)} pack →
                </Link>
              </section>
            </SaleOffer>
          ) : null}
        </main>
        <PublicFooter />
      </div>
    </SalePage>
  )
}
