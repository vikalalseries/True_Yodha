import type { Metadata, Viewport } from "next"
import localFont from "next/font/local"
import { headers } from "next/headers"
import Script from "next/script"
import { Providers } from "@/components/providers"
import { RoutePerfProbe } from "@/components/loading/route-loading"
import { COLD_OPEN_SCRIPT } from "@/lib/platform/cold-open"
import "./globals.css"
// Progressive-nav chrome (Myro wordmark, journey tabs/counts, live dot). Disjoint
// from globals.css's topbar rules — loaded globally here because the shared
// AuthedTopStrip renders on both the app shell and the public bar's authed view.
import "@/components/nav/nav.css"

// Product UI is the platform stack (--tm-font-sans). No webfont on chrome.
// Editorial serif reserved for long-form READING surfaces only (newsletter
// article prose + audit artifact). Exposed as --font-newsreader → --tm-font-reading.
//
// Self-hosted, NOT next/font/google. Newsreader is absent from Next's bundled
// Capsize metrics DB (14.2.35), and next/font/google downloads the file list
// Google's CSS returns at BUILD time — a response Google varies per
// environment without changing the font name, so CI intermittently received a
// file URL with no extension and crashed the loader. The two variable woff2
// below (latin, opsz 6–72, wght 200–800, roman + italic — the whole surface the
// reading CSS uses) are checked in, so the build is deterministic and never
// touches Google. Regenerate with scripts/fetch-newsreader.js.
const newsreader = localFont({
  src: [
    { path: "./fonts/newsreader-latin-normal.woff2", weight: "200 800", style: "normal" },
    { path: "./fonts/newsreader-latin-italic.woff2", weight: "200 800", style: "italic" },
  ],
  variable: "--font-newsreader",
  display: "swap",
  // Serif reference for the size-adjust fallback (the CSS stack falls back to
  // Georgia / Times New Roman), computed locally by fontkit — no bundled-metrics
  // lookup, so no "font override values" warning.
  adjustFontFallback: "Times New Roman",
})

export const metadata: Metadata = {
  metadataBase: new URL("https://www.himyro.com"),
  title: "Myro — Prepare for MNC Jobs Hiring in India",
  description:
    "Save your master CV, tailor versions for internships and jobs, and know which resume to send next.",
  manifest: "/manifest.webmanifest",
  applicationName: "Myro",
  appleWebApp: {
    capable: true,
    statusBarStyle: "black-translucent",
    title: "Myro",
  },
  robots: { index: true, follow: true },
  // OG + Twitter images are produced by app/opengraph-image.tsx (and the
  // per-profile override at app/profile/[ninja]/opengraph-image.tsx) via the
  // Next 14 file convention. Do NOT set `images:` here — the file convention
  // takes precedence only when no manual URL overrides it.
  openGraph: {
    type: "website",
    url: "https://www.himyro.com",
    title: "Myro — Prepare for MNC Jobs Hiring in India",
    description:
      "Save your master CV, tailor versions for internships and jobs, and know which resume to send next.",
    siteName: "Myro",
  },
  twitter: {
    card: "summary_large_image",
    title: "Myro — Prepare for MNC Jobs Hiring in India",
    description:
      "Save your master CV, tailor versions for internships and jobs, and know which resume to send next.",
  },
  icons: {
    icon: [
      { url: "/brand/favicon-32.png", sizes: "32x32", type: "image/png" },
      { url: "/brand/icon-512.png", sizes: "512x512", type: "image/png" },
    ],
    apple: "/brand/apple-touch-icon.png",
  },
}

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  minimumScale: 1,
  // Match the mobile browser chrome to the resolved surface (follow-OS default).
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: "#F9F9F9" },
    { media: "(prefers-color-scheme: dark)", color: "#191918" },
  ],
  viewportFit: "cover",
}

// Flash-free theme resolution, single source of truth = the `myro-surface`
// key owned by lib/hooks/use-surface.ts:
//   "light" | "dark"  → explicit user override (honored verbatim)
//   absent / invalid   → follow the OS (prefers-color-scheme)
// This MUST match use-surface's default (system), or a no-pref visitor on a
// dark OS flashes light-then-dark. Runs beforeInteractive so the resolved
// surface is on <html> before first paint; `color-scheme` is set too so native
// form controls / scrollbars match.
const SURFACE_INIT = `(function(){try{var s=localStorage.getItem('myro-surface');if(s!=='light'&&s!=='dark'){s=(window.matchMedia&&window.matchMedia('(prefers-color-scheme: dark)').matches)?'dark':'light';}var d=document.documentElement;d.dataset.surface=s;d.style.colorScheme=s;}catch(e){document.documentElement.dataset.surface='light';}})();`

// Flash-free accent resolution (backlog ND15) — mirrors SURFACE_INIT. Source
// of truth = the `myro-accent` localStorage key owned by lib/hooks/use-accent.ts.
// Absent/invalid → "signal" (the default every existing user already sees).
const ACCENT_INIT = `(function(){try{var a=localStorage.getItem('myro-accent');document.documentElement.dataset.accent=(a==='forge')?'forge':'signal';}catch(e){document.documentElement.dataset.accent='signal';}})();`

export default function RootLayout({ children }: { children: React.ReactNode }) {
  const nonce = headers().get("x-nonce") ?? undefined

  return (
    <html
      lang="en"
      className={newsreader.variable}
      data-accent="signal"
      data-surface="light"
      suppressHydrationWarning
    >
      <body className="font-sans antialiased">
        {/* Blocking, on purpose. next/script beforeInteractive only queues
            work for the Next runtime, which is after this body has parsed.
            A logged-out app open of /market must leave before the jobs
            skeleton below is parsed. */}
        <script
          id="myro-cold-open"
          nonce={nonce}
          dangerouslySetInnerHTML={{ __html: COLD_OPEN_SCRIPT }}
        />
        <Script id="myro-surface-init" strategy="beforeInteractive" nonce={nonce}>
          {SURFACE_INIT}
        </Script>
        <Script id="myro-accent-init" strategy="beforeInteractive" nonce={nonce}>
          {ACCENT_INIT}
        </Script>
        <Providers>
          {/* Mounted once, above every route group, so it survives the
              navigations it measures — and so it covers /onboarding, which
              sits outside (authed) and is where the journey actually starts. */}
          <RoutePerfProbe />
          {children}
        </Providers>
      </body>
    </html>
  )
}
