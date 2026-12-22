"use client"

/**
 * Settings › Notifications: the bell's two switches (Notifications v2).
 *
 * The GitHub-style preview also had "Weekly digest email". That email (#59)
 * sends nothing until it is approved, so it gets a switch when it exists: a
 * toggle for mail that never arrives is a dead control.
 */

import { useQuery, useQueryClient } from "@tanstack/react-query"

import { notifications as notificationsApi, type BellPrefs } from "@/lib/api"
import { dataKeys } from "@/lib/domain-data"

const ROWS: { key: keyof BellPrefs; label: string; desc: string }[] = [
  { key: "new_matches", label: "New matches", desc: "Roles Myro finds for your direction." },
  { key: "submit_reminders", label: "“Did you submit?”", desc: "After you open a company's apply page." },
]

export function NotificationPrefs({
  token,
  sectionHeader,
  rowStyle,
  rowLabel,
  rowDesc,
}: {
  token: string
  sectionHeader: React.CSSProperties
  rowStyle: React.CSSProperties
  rowLabel: React.CSSProperties
  rowDesc: React.CSSProperties
}) {
  const qc = useQueryClient()
  const key = ["notifications", "prefs"] as const
  const prefs = useQuery({ queryKey: key, queryFn: () => notificationsApi.prefs(token), staleTime: 60_000 })

  const flip = (name: keyof BellPrefs) => {
    const current = prefs.data
    if (!current) return
    const next = { ...current, [name]: !current[name] }
    qc.setQueryData(key, next)
    void notificationsApi.savePrefs(token, { [name]: next[name] }).then(
      (held) => qc.setQueryData(key, held),
      () => qc.setQueryData(key, current),
    ).finally(() => {
      void qc.invalidateQueries({ queryKey: dataKeys.notifications() })
      void qc.invalidateQueries({ queryKey: dataKeys.notificationsUnread() })
    })
  }

  return (
    <>
      <div style={sectionHeader}>Notifications</div>
      {ROWS.map((row) => {
        const on = prefs.data?.[row.key] ?? true
        return (
          <div key={row.key} style={{ ...rowStyle, flexDirection: "row", alignItems: "center", justifyContent: "space-between" }}>
            <div style={{ paddingRight: 16 }}>
              <div style={rowLabel}>{row.label}</div>
              <div style={rowDesc}>{row.desc}</div>
            </div>
            <button
              type="button"
              role="switch"
              aria-checked={on}
              aria-label={row.label}
              disabled={!prefs.data}
              onClick={() => flip(row.key)}
              className="tm-control-focus"
              style={{
                flexShrink: 0, width: 44, height: 26, borderRadius: 10, padding: 3, cursor: "pointer",
                border: "1px solid var(--tm-int-border)",
                background: on ? "var(--tm-interactive)" : "var(--tm-border-soft)",
                display: "flex", justifyContent: on ? "flex-end" : "flex-start",
                transition: "background var(--tm-dur) var(--tm-ease)",
              }}
            >
              <span style={{
                width: 18, height: 18, borderRadius: "50%",
                background: on ? "var(--tm-interactive-fg)" : "var(--tm-text-faint)",
              }} />
            </button>
          </div>
        )
      })}
    </>
  )
}
