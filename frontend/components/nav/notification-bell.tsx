"use client"

import { useState } from "react"
import Link from "next/link"
import { useRouter } from "next/navigation"
import { useQuery, useQueryClient } from "@tanstack/react-query"
import { notifications as notificationsApi, type BellEntry } from "@/lib/api"
import { dataKeys } from "@/lib/domain-data"
import { useAuth } from "@/lib/hooks/use-auth"
import { formatRelativeAge } from "@/lib/format"
import { openRefreshGate } from "@/store/refreshGateStore"
import "./notification-bell.css"

/* The bell, after the GitHub-style preview (Notifications v2, 2026-12-23).

   New          what changed for you, one row per subject; several roles you
                were on that closed are ONE row with each role inside it. The
                badge counts these, and only these.
   In progress  what you started and left: an Apply click you have not
                answered, a CV ready to send, a Prep room half done. Worked out
                when the bell opens, never stored, never in the badge.

   The server decides both (`services/bell.py`); this only draws them. The
   badge used to be read from the inbox, which loaded only once the bell was
   open, so it never showed until someone had already clicked. It polls now. */

const BADGE_POLL_MS = 60_000

export function NotificationBell() {
  const { token } = useAuth()
  const router = useRouter()
  const qc = useQueryClient()
  const [open, setOpen] = useState(false)

  const badge = useQuery({
    queryKey: dataKeys.notificationsUnread(),
    queryFn: () => notificationsApi.unreadCount(token!),
    enabled: !!token,
    refetchInterval: BADGE_POLL_MS,
    refetchIntervalInBackground: false,
    staleTime: 30_000,
  })
  const bell = useQuery({
    queryKey: dataKeys.notifications(),
    queryFn: () => notificationsApi.list(token!),
    enabled: !!token && open,
    staleTime: 30_000,
  })
  const unreadCount = bell.data?.unread_count ?? badge.data?.count ?? 0
  const fresh = bell.data?.new ?? []
  const progress = bell.data?.in_progress ?? []

  const refresh = () => {
    void qc.invalidateQueries({ queryKey: dataKeys.notificationsUnread() })
    void qc.invalidateQueries({ queryKey: dataKeys.notifications() })
  }

  const markRead = (entry: BellEntry) => {
    if (entry.unread && entry.ids.length > 0) {
      void notificationsApi.markRead(token!, entry.ids).then(refresh)
    }
  }

  const go = (entry: BellEntry, url: string | null = entry.action_url) => {
    markRead(entry)
    setOpen(false)
    if (url) router.push(url)
  }

  /** Run the search the new-roles row is about. The gate lives on /market, so
   *  off-market we hand off through the URL and /market opens it on arrival. */
  const runSearch = (entry: BellEntry) => {
    markRead(entry)
    setOpen(false)
    if (window.location.pathname === "/market") openRefreshGate()
    else router.push("/market?search=1")
  }

  if (!token) return null

  const empty = fresh.length === 0 && progress.length === 0
  const badgeText = unreadCount > 9 ? "9+" : String(unreadCount)

  return (
    <div className="tm-bell">
      <button
        type="button"
        className="tm-bell-btn"
        aria-label={unreadCount > 0 ? `Notifications (${badgeText} unread)` : "Notifications"}
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
      >
        <BellIcon />
        {unreadCount > 0 && (
          <span className="tm-bell-badge" aria-hidden>{badgeText}</span>
        )}
      </button>

      {open && (
        <>
          <div className="tm-bell-scrim" onClick={() => setOpen(false)} aria-hidden />
          <div className="tm-bell-panel" role="dialog" aria-label="Notifications">
            <div className="tm-bell-head">
              <span>Notifications</span>
              {unreadCount > 0 ? (
                <button
                  type="button"
                  className="tm-bell-act is-quiet"
                  onClick={() => void notificationsApi.markRead(token).then(refresh)}
                >
                  Mark all read
                </button>
              ) : null}
            </div>

            {bell.isLoading ? (
              <div className="tm-bell-empty">Loading…</div>
            ) : empty ? (
              <div className="tm-bell-empty">
                <span className="tm-bell-empty-title">You’re all caught up</span>
              </div>
            ) : (
              <ul className="tm-bell-list">
                {fresh.map((entry) =>
                  entry.kind === "new_jobs" ? (
                    <li key={entry.key} className="tm-bell-newjobs">
                      <span className="tm-bell-newjobs-title">{entry.title}</span>
                      {entry.body && <span className="tm-bell-newjobs-body">{entry.body}</span>}
                      <button type="button" className="tm-bell-act is-primary" onClick={() => runSearch(entry)}>
                        Run Myro Search · Free
                      </button>
                    </li>
                  ) : entry.items.length > 1 ? (
                    <li key={entry.key} className={`tm-bell-group${entry.unread ? " is-unread" : ""}`}>
                      <span className="tm-bell-dot" aria-hidden data-on={entry.unread} />
                      <span className="tm-bell-rowbody">
                        <span className="tm-bell-rowtitle">{entry.title}</span>
                        {entry.body && <span className="tm-bell-rowmatch">{entry.body}</span>}
                        <ul className="tm-bell-items">
                          {entry.items.map((item) => (
                            <li key={item.title}>
                              {item.action_url ? (
                                <Link
                                  href={item.action_url}
                                  className="tm-link"
                                  onClick={() => { markRead(entry); setOpen(false) }}
                                >
                                  {item.title}
                                </Link>
                              ) : item.title}
                            </li>
                          ))}
                        </ul>
                        <span className="tm-bell-rowtime">{relTime(entry.at)}</span>
                      </span>
                    </li>
                  ) : (
                    <li key={entry.key}>
                      <BellRow entry={entry} onOpen={() => go(entry)} />
                    </li>
                  ),
                )}
                {progress.length > 0 ? (
                  <li className="tm-bell-section" aria-hidden>In progress</li>
                ) : null}
                {progress.map((entry) => (
                  <li key={entry.key}>
                    <BellRow entry={entry} onOpen={() => go(entry)} />
                  </li>
                ))}
              </ul>
            )}
          </div>
        </>
      )}
    </div>
  )
}

function BellRow({ entry, onOpen }: { entry: BellEntry; onOpen: () => void }) {
  return (
    <button
      type="button"
      className={`tm-bell-row${entry.unread ? " is-unread" : ""}`}
      onClick={onOpen}
    >
      <span className="tm-bell-dot" aria-hidden data-on={entry.unread} />
      <span className="tm-bell-rowbody">
        <span className="tm-bell-rowtitle">{entry.title}</span>
        {entry.body && <span className="tm-bell-rowmatch">{entry.body}</span>}
        {entry.kind === "cv_analysis" && entry.state === "processing" && (
          <span className="tm-bell-rowstate">In progress</span>
        )}
        {entry.at ? <span className="tm-bell-rowtime">{relTime(entry.at)}</span> : null}
      </span>
      <span className="tm-bell-go" aria-hidden>→</span>
    </button>
  )
}

function relTime(iso: string): string {
  const t = new Date(iso).getTime()
  return Number.isNaN(t) ? "" : formatRelativeAge(t)
}

function BellIcon() {
  return (
    <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
      <path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9" />
      <path d="M10.3 21a1.94 1.94 0 0 0 3.4 0" />
    </svg>
  )
}
