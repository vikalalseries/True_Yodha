"use client"

import { Button } from "@/components/ui/button"
import { formatCount } from "@/lib/format"

/** How many directory rows a phone shows before asking. The CSS matches. */
export const PHONE_ROWS = 30

/** Phone only (CSS): the rest of the directory is in the page, just folded. */
export function ShowAllCompanies({ total, folded, onShow }: {
  total: number
  folded: boolean
  onShow: () => void
}) {
  if (!folded || total <= PHONE_ROWS) return null
  return (
    <Button variant="neutral" className="cd-more" onClick={onShow}>
      Show all {formatCount(total)} companies
    </Button>
  )
}
