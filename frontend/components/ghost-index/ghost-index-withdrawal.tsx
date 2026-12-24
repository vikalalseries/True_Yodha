import Link from "next/link"
import "./ghost-index.css"

/**
 * Dated withdrawal notice for /ghost-index and /ghost-index/method.
 *
 * Every Ghost Job Index rate was withdrawn on 2026-12-24 after an audit found
 * that most roles counted as still advertised had been checked at an incomplete
 * web address and the remaining closure evidence could not carry employer-level
 * or sector-level claims (marketing/OUTREACH.md §2C). No rates and no employer
 * names appear here until the verification pipeline is rebuilt end-to-end.
 */

export const WITHDRAWAL_DATE = "24 December 2026"

export function GhostIndexWithdrawal() {
  return (
    <article className="gi-root tm-page-enter">
      <header className="gi-head">
        <p className="gi-eyebrow">
          Verification ledger
          <span className="gi-stamp">Withdrawn · {WITHDRAWAL_DATE}</span>
        </p>
        <h1 className="gi-title">Ghost Job Index</h1>
        <p className="gi-lede">
          All Ghost Job Index rates were withdrawn on {WITHDRAWAL_DATE} while we
          rebuild how listing closures are verified against employer hiring
          systems.
        </p>
      </header>

      <section className="gi-notice" aria-label="Withdrawal notice">
        <p className="gi-notice-label">Notice of withdrawal — {WITHDRAWAL_DATE}</p>
        <p>
          An audit of our closure records found that most listings counted as
          still advertised had been checked at an incorrect web address, and the
          remaining closed-role sample could not support employer-level or
          sector-level rates with the accuracy our readers expect.
        </p>
        <p>
          We have removed every ghost-job and still-advertised rate across Myro
          rather than publish uncertain figures. The index will return only once
          our verification pipeline has been rebuilt and audited end-to-end.
        </p>
      </section>

      <section className="gi-note" aria-label="Where live hiring data remains available">
        <h2 className="gi-h2">Verified live hiring data</h2>
        <p>
          Myro&apos;s live openings, employer directories and skill demand data
          are unaffected. They are read directly from employer career pages and
          updated daily.
        </p>
        <ul className="gi-facts">
          <li>
            <b>
              <Link className="tm-link" href="/hiring">Hiring by Sector</Link>
            </b>{" "}
            — live roles, employer counts, 30-day hiring momentum and the
            most-asked skills across sectors in India.
          </li>
          <li>
            <b>
              <Link className="tm-link" href="/partners">Hiring Research</Link>
            </b>{" "}
            — early-career hiring shares by stream, skill demand by city and
            complimentary research briefs for colleges and hiring teams.
          </li>
          <li>
            <b>
              <Link className="tm-link" href="/companies">Companies</Link>
            </b>{" "}
            — current open roles read directly from tracked MNC career portals.
          </li>
          <li>
            <b>
              <Link className="tm-link" href="/ghost-index/method">Archived method (v2)</Link>
            </b>{" "}
            — the retired specification kept on record for transparency while
            the new verification rule is built.
          </li>
        </ul>
        <p className="gi-correct">
          Questions about this withdrawal or our hiring data: write to{" "}
          <a className="tm-link" href="mailto:hello@himyro.com">hello@himyro.com</a>.
        </p>
      </section>
    </article>
  )
}

export function GhostIndexMethodArchive() {
  return (
    <article className="gi-root tm-page-enter">
      <header className="gi-head">
        <p className="gi-eyebrow">
          Method archive
          <span className="gi-stamp">ghost-index-v2 · withdrawn {WITHDRAWAL_DATE}</span>
        </p>
        <h1 className="gi-title">How the Ghost Job Index was measured</h1>
        <p className="gi-lede">
          This page records the retired v2 definition behind the{" "}
          <Link className="tm-link" href="/ghost-index">Ghost Job Index</Link>.
          All published figures from this method were withdrawn on{" "}
          {WITHDRAWAL_DATE} while we rebuild closed-role verification.
        </p>
      </header>

      <section className="gi-notice" aria-label="Withdrawal notice">
        <p className="gi-notice-label">Withdrawn on {WITHDRAWAL_DATE}</p>
        <p>
          An audit found that most roles counted under this definition came from
          listings our checker had requested at an incorrect web address, and
          the remaining closed-role evidence is being rebuilt. No ghost-job or
          still-advertised rates are currently published.
        </p>
        <p>
          For current verified hiring counts and skill demand, see{" "}
          <Link className="tm-link" href="/hiring">Hiring by Sector</Link> or{" "}
          <Link className="tm-link" href="/partners">Hiring Research</Link>.
        </p>
      </section>

      <section className="gi-note">
        <h2 className="gi-h2">Where the listings come from</h2>
        <p>
          Myro reads job listings from employer hiring systems directly rather
          than from job boards. Each listing keeps the address it was read from,
          so it can be re-checked at that same source later.
        </p>

        <h2 className="gi-h2">The two signals (v2, retired)</h2>
        <p>
          <b>The hiring system.</b> A verifier requests the listing at its own
          address. A listing is <b>closed</b> only on an explicit answer: the
          page is gone, or it says in words that the role is no longer open. A
          request that is blocked, rate-limited, redirected or timed out
          produces <b>no verdict</b>. An employer&apos;s system refusing our
          check is not evidence a role ended.
        </p>
        <p>
          <b>The careers feed.</b> Separately, the listing is looked for in the
          feed the employer publishes. That gives two facts: when the feed last
          carried the listing, and whether it has since stopped carrying it.
        </p>

        <h2 className="gi-h2">What v2 counted</h2>
        <p>
          Under v2, a listing was counted when its hiring system had
          conclusively stopped serving the role and the employer&apos;s feed had
          never since been seen without it. Only listings watched on <b>both</b>{" "}
          sides could be judged either way.
        </p>

        <h2 className="gi-h2">Address-verification defects</h2>
        <p>
          An address missing part of its path cannot reach a real listing, so a
          &quot;not found&quot; response from that address is a fact about the
          address rather than about the role. After discovering an additional
          class of malformed addresses during our December 2026 review, we
          withdrew every published figure rather than patch around questionable
          closure evidence.
        </p>

        <h2 className="gi-h2">Minimum sample rule</h2>
        <p>
          An employer or sector was published only once at least 20 of its
          closed roles had been watched on both sides. Below that threshold, a
          percentage is noise and printing it beside a company name makes a
          claim the evidence cannot carry.
        </p>

        <h2 className="gi-h2">What the method cannot see</h2>
        <ul className="gi-facts">
          <li>
            <b>Intent.</b> Automated checks can observe whether an ad is up,
            never why. An oversight, a slow feed sync and a kept ad look
            identical from outside.
          </li>
          <li>
            <b>The employer&apos;s own timeline.</b> Every duration is measured
            from our observation, not from an employer&apos;s internal
            requisition close date.
          </li>
          <li>
            <b>Roles that reopened.</b> A role that closed and was later
            reposted at the same address can look like an uninterrupted ad.
          </li>
          <li>
            <b>Employers we do not track,</b> and listings whose checks never
            reached a verdict.
          </li>
        </ul>

        <h2 className="gi-h2">Corrections</h2>
        <p>
          If any Myro hiring figure appears wrong, we check it against the
          stored evidence and publish the correction. Write to{" "}
          <a className="tm-link" href="mailto:hello@himyro.com">hello@himyro.com</a>.
        </p>

        <h2 className="gi-h2">Version history</h2>
        <ul className="gi-facts">
          <li>
            <b>v2</b>, withdrawn {WITHDRAWAL_DATE}. Counted a listing when the
            feed had never since been seen without it; pulled pending a full
            rebuild of closed-role verification.
          </li>
          <li>
            <b>v1</b>, never published. Counted any feed sighting dated at or
            after the close, which reflected re-check timing rather than
            employer behaviour, and was replaced before release.
          </li>
        </ul>
      </section>
    </article>
  )
}
