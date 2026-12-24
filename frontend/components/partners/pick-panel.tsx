"use client"

import { useId, useState } from "react"

export interface PickRow { label: string; value: number; shown: string; detail?: string }
export interface PickGroup { key: string; note: string; rows: PickRow[] }

/** One chart, one picker. Every group is in the first HTML, so a reader with no
 *  script still sees the numbers; picking only decides which one is showing. */
export function PickPanel({ label, groups, max }: { label: string; groups: PickGroup[]; max?: number }) {
  const id = useId()
  const [picked, setPicked] = useState(groups[0]?.key)
  if (groups.length === 0) return null
  return (
    <div>
      <div className="pd-picks" role="group" aria-label={label}>
        {groups.map((group) => (
          <button
            key={group.key}
            type="button"
            className="pd-pick"
            aria-pressed={group.key === picked}
            aria-controls={`${id}-${group.key}`}
            onClick={() => setPicked(group.key)}
          >
            {group.key}
          </button>
        ))}
      </div>
      {groups.map((group) => {
        const top = max ?? Math.max(...group.rows.map((row) => row.value))
        return (
          <div key={group.key} id={`${id}-${group.key}`} hidden={group.key !== picked}>
            <BarList rows={group.rows} max={top} />
            <p className="pd-src">{group.note}</p>
          </div>
        )
      })}
    </div>
  )
}

export function BarList({ rows, max }: { rows: PickRow[]; max: number }) {
  return (
    <ul className="pd-bars">
      {rows.map((row) => (
        <li key={row.label}>
          <span className="pd-bar-label">{row.label}</span>
          <span className="pd-bar" aria-hidden="true">
            <span style={{ width: `${Math.min(100, (100 * row.value) / max)}%` }} />
          </span>
          <span className="pd-bar-value">{row.shown}</span>
          {row.detail ? <span className="pd-bar-detail">{row.detail}</span> : null}
        </li>
      ))}
    </ul>
  )
}
