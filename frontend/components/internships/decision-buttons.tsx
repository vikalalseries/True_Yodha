"use client"

import { Button } from "@/components/ui/button"

export interface Decision<T extends string> {
  value: T
  label: string
  /** This choice is already how things stand. */
  settled?: boolean
}

/**
 * Two answers to one request. The pressed one is busy; the other is unavailable
 * until the answer lands, so a second write cannot be sent over the first.
 */
export function DecisionButtons<T extends string>({
  options,
  deciding,
  onDecide,
}: {
  options: [Decision<T>, Decision<T>]
  /** The choice being saved, or null. */
  deciding: T | null
  onDecide: (value: T) => void
}) {
  return (
    <div className="intern-actions">
      {options.map((option, i) => (
        <Button
          key={option.value}
          variant={i === 0 ? "solid" : "neutral"}
          className="h-11"
          loading={deciding === option.value}
          disabled={option.settled || (deciding !== null && deciding !== option.value)}
          onClick={() => onDecide(option.value)}
        >
          {option.label}
        </Button>
      ))}
    </div>
  )
}
