"use client"

/**
 * Modal header for Myro Search — title and close control.
 *
 * The 5-step progress ribbon was retired once conversational diagnosis moved
 * into Myro Mentor (`store/mentorStore`): Myro Search is now a single fast
 * chip-and-Run launcher.
 */

import { Icon } from "@/components/cv/builder/icons"

export function PreflightHeader({
  onClose,
  closable = true,
}: {
  onClose: () => void
  /** A run in flight has been charged for. Closing mid-stream would hide it,
   *  so the exit leaves rather than pretending the modal is dismissible. */
  closable?: boolean
}) {
  return (
    <div className="pf-head">
      <div className="pf-head-row">
        <span className="pf-head-spacer" aria-hidden />

        <div className="pf-eyebrow">Myro Search</div>

        {closable ? (
          <button type="button" className="pf-close tm-control-focus" onClick={onClose} aria-label="Close">
            <Icon name="x" size={18} />
          </button>
        ) : (
          <span className="pf-head-spacer" aria-hidden />
        )}
      </div>
    </div>
  )
}
