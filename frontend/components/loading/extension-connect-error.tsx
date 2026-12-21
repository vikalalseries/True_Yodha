import Link from "next/link"

import { Button } from "@/components/ui/button"

/** The handshake failed or the link is bad: say so, and give the tab a way out. */
export function ConnectError({ message }: { message: string }) {
  return (
    <main className="flex min-h-dvh flex-col items-center justify-center gap-5 px-6 text-center">
      <p className="max-w-sm text-balance text-[15px] leading-relaxed text-[var(--text-primary,#e8e8ea)]">
        {message}
      </p>
      <Button nativeButton={false} variant="outline" render={<Link href="/" />}>
        Back to Myro
      </Button>
    </main>
  )
}
