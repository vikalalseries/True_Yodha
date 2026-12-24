"use client"

import { Moon, Sun } from "lucide-react"

import { Button } from "@/components/ui/button"
import { useSurface } from "@/lib/hooks/use-surface"
import "./top-search.css"

/** One press flips light and dark. "Follow the system" stays in the account menu. */
export function ThemeToggle() {
  const { setPref } = useSurface()
  return (
    <Button
      variant="neutral"
      size="icon-md"
      aria-label="Switch light or dark theme"
      // Read the page itself: the account menu can change the theme too.
      onClick={() => setPref(document.documentElement.dataset.surface === "dark" ? "light" : "dark")}
    >
      <Moon size={16} strokeWidth={1.5} aria-hidden className="tm-theme-toggle-moon" />
      <Sun size={16} strokeWidth={1.5} aria-hidden className="tm-theme-toggle-sun" />
    </Button>
  )
}
