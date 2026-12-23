"use client"

import { ArrowUp } from "lucide-react"

import { Button } from "@/components/ui/button"

/**
 * Send. Empty is a rule about the text, so it disables; a running send is not,
 * so it stays pressable and says so with the dots in place of the arrow (an
 * icon button has no label for the dots to sit beside). A second press while it
 * runs is refused by the Button, and the store guards it too.
 */
export function ChatSendButton({ hasText, pending, onSend }: {
  hasText: boolean
  pending: boolean
  onSend: () => void
}) {
  return (
    <Button
      type="button"
      variant="solid"
      size="icon-md"
      aria-label="Send"
      className="min-h-11 min-w-11"
      loading={pending}
      disabled={!hasText}
      onClick={onSend}
    >
      {pending ? null : <ArrowUp aria-hidden="true" />}
    </Button>
  )
}
