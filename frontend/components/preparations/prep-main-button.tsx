"use client"

import * as React from "react"
import Link from "next/link"
import { ExternalLink } from "lucide-react"
import { Button } from "@/components/ui/button"
import { applyLinkAttrs } from "@/lib/jobs/apply-transport"
import type { useApplyCapture } from "@/components/jobs/use-apply-capture"
import type { RoomMoveAction } from "./prep-actions-model"

export function MainButton({
  move,
  capture,
  onOpenStep,
  onStartDrill,
  className,
}: {
  move: RoomMoveAction
  capture?: ReturnType<typeof useApplyCapture>
  onOpenStep?: (stepNumber: number) => void
  onStartDrill?: (skillKey: string, level: number) => void
  className?: string
}) {
  if (move.kind === "tailor") {
    return (
      <Button
        variant="solid"
        size="sm"
        className={className}
        nativeButton={false}
        render={<Link href={move.href} />}
      >
        {move.label}
      </Button>
    )
  }
  if (move.kind === "apply") {
    if (capture) {
      return (
        <Button
          variant="solid"
          size="sm"
          className={className}
          nativeButton={false}
          render={
            <a
              {...applyLinkAttrs(capture.target)}
              onClick={capture.onApply}
            />
          }
        >
          {move.label}
          {move.isHosted ? null : <ExternalLink size={13} aria-hidden strokeWidth={1.75} />}
        </Button>
      )
    }
    if (move.isHosted) {
      return (
        <Button
          variant="solid"
          size="sm"
          className={className}
          nativeButton={false}
          render={<Link href={move.url} />}
        >
          {move.label}
        </Button>
      )
    }
    return (
      <Button
        variant="solid"
        size="sm"
        className={className}
        nativeButton={false}
        render={
          <a
            href={move.url}
            target="_blank"
            rel="noopener noreferrer"
          />
        }
      >
        {move.label}
        <ExternalLink size={13} aria-hidden strokeWidth={1.75} />
      </Button>
    )
  }
  if (move.kind === "drill") {
    return (
      <Button
        variant="solid"
        size="sm"
        className={className}
        onClick={() => onStartDrill?.(move.skillKey, move.level)}
      >
        {move.label}
      </Button>
    )
  }
  if (move.kind === "step") {
    return (
      <Button
        variant="solid"
        size="sm"
        className={className}
        onClick={() => onOpenStep?.(move.stepNumber)}
      >
        {move.label}
      </Button>
    )
  }
  return (
    <Button
      variant="solid"
      size="sm"
      className={className}
      nativeButton={false}
      render={<Link href={move.href} />}
    >
      {move.label}
    </Button>
  )
}
